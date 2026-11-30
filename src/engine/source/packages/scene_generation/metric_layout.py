from __future__ import annotations

import hashlib
import heapq
import json
import math
import random
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from shapely import affinity  # type: ignore[import-untyped]
from shapely.geometry import LineString, Point, Polygon, box  # type: ignore[import-untyped]
from shapely.ops import unary_union  # type: ignore[import-untyped]

from packages.asset_registry.front_certification import definition_for_category
from packages.core.files import atomic_write_text


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


Point2 = tuple[float, float]


def _validate_unit_point(value: Point2, *, label: str) -> Point2:
    if len(value) != 2 or not all(math.isfinite(float(item)) for item in value):
        raise ValueError(f"{label} must contain two finite coordinates")
    if not all(0.0 <= float(item) <= 1.0 for item in value):
        raise ValueError(f"{label} must be normalized to [0, 1]")
    return float(value[0]), float(value[1])


def _polygon(value: list[Point2], *, label: str) -> Polygon:
    if len(value) < 3:
        raise ValueError(f"{label} requires at least three points")
    polygon = Polygon(value)
    if polygon.is_empty or not polygon.is_valid or polygon.area <= 1.0e-9:
        raise ValueError(f"{label} is not a valid non-empty polygon")
    return polygon


class BlueprintMetricZoneHint(_StrictModel):
    zone_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    polygon_uv: list[Point2] = Field(min_length=3)

    @field_validator("polygon_uv")
    @classmethod
    def validate_polygon(cls, value: list[Point2]) -> list[Point2]:
        points = [_validate_unit_point(point, label="zone polygon point") for point in value]
        _polygon(points, label="zone polygon")
        return points


class BlueprintMetricEntityHint(_StrictModel):
    entity_id: str = Field(min_length=1)
    center_uv: Point2
    yaw_deg: float
    zone_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")

    @field_validator("center_uv")
    @classmethod
    def validate_center(cls, value: Point2) -> Point2:
        return _validate_unit_point(value, label="entity center_uv")

    @field_validator("yaw_deg")
    @classmethod
    def normalize_yaw(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("yaw_deg must be finite")
        return ((float(value) + 180.0) % 360.0) - 180.0


class BlueprintOpeningHint(_StrictModel):
    opening_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    kind: Literal["door", "window"]
    keep_out_polygon_uv: list[Point2] = Field(min_length=3)

    @model_validator(mode="before")
    @classmethod
    def normalize_inward_keep_out_alias(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        if "keep_out_polygon_uv" not in value and "inward_keep_out_polygon_uv" in value:
            normalized = dict(value)
            normalized["keep_out_polygon_uv"] = normalized.pop("inward_keep_out_polygon_uv")
            return normalized
        return value

    @field_validator("keep_out_polygon_uv")
    @classmethod
    def validate_polygon(cls, value: list[Point2]) -> list[Point2]:
        points = [_validate_unit_point(point, label="opening keep-out point") for point in value]
        _polygon(points, label="opening keep-out polygon")
        return points


class BlueprintMetricHints(_StrictModel):
    """Scale-free geometry read from the frozen top-down blueprint."""

    schema_version: Literal["1.0"] = "1.0"
    room_outline_uv: list[Point2] = Field(
        default_factory=lambda: [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)],
        min_length=3,
    )
    zones: list[BlueprintMetricZoneHint] = Field(min_length=1)
    entities: list[BlueprintMetricEntityHint] = Field(min_length=1)
    openings: list[BlueprintOpeningHint] = Field(default_factory=list)
    route_centerline_uv: list[Point2] = Field(min_length=2)
    robot_start_uv: Point2

    @field_validator("room_outline_uv", "route_centerline_uv")
    @classmethod
    def validate_normalized_points(cls, value: list[Point2]) -> list[Point2]:
        return [_validate_unit_point(point, label="blueprint point") for point in value]

    @field_validator("robot_start_uv")
    @classmethod
    def validate_robot_start(cls, value: Point2) -> Point2:
        return _validate_unit_point(value, label="robot_start_uv")

    @model_validator(mode="after")
    def validate_references(self) -> BlueprintMetricHints:
        _polygon(self.room_outline_uv, label="room outline")
        zone_ids = [zone.zone_id for zone in self.zones]
        if len(zone_ids) != len(set(zone_ids)):
            raise ValueError("blueprint metric zone IDs must be unique")
        entity_ids = [entity.entity_id for entity in self.entities]
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError("blueprint metric entity IDs must be unique")
        unknown_zones = {entity.zone_id for entity in self.entities} - set(zone_ids)
        if unknown_zones:
            raise ValueError(f"metric entities reference unknown zones: {sorted(unknown_zones)}")
        opening_ids = [opening.opening_id for opening in self.openings]
        if len(opening_ids) != len(set(opening_ids)):
            raise ValueError("blueprint opening IDs must be unique")
        return self


class MetricZone(_StrictModel):
    zone_id: str
    # Multi-room Metric V3 requires this field.  It stays optional so V1/V2
    # single-room manifests remain byte-compatible and continue to validate.
    room_id: str | None = None
    polygon_xy_m: list[Point2] = Field(min_length=3)

    @model_validator(mode="after")
    def validate_polygon(self) -> MetricZone:
        _polygon(self.polygon_xy_m, label=f"metric zone {self.zone_id}")
        return self


class MetricEntityLayout(_StrictModel):
    entity_id: str
    # Explicit room ownership is mandatory in MultiRoomMetricLayoutSpec and
    # optional for historical single-room MetricLayoutSpec records.
    room_id: str | None = None
    center_xy_m: Point2
    yaw_deg: float
    footprint_m: Point2
    zone_id: str
    zone_polygon_xy_m: list[Point2] = Field(min_length=3)
    parent_entity_id: str | None = None
    mount: str = "FLOOR"
    # Bottom-surface elevation is part of Metric V2 geometry truth.  Historical
    # floor assets remain at zero, while objects inside/on furniture can no
    # longer be silently flattened onto the room floor during USD composition.
    base_elevation_m: float = Field(default=0.0, ge=0.0)
    allow_natural_perturbation: bool = True
    # Asset-first v2 fields.  They remain optional only so historical 1.0
    # contracts can still be read; MetricLayoutSpec enforces every field for a
    # 2.0 layout before it can enter scene composition.
    asset_id: str | None = None
    asset_sha256: str | None = None
    asset_descriptor_ref: str | None = None
    asset_locked: bool = False
    canonical_uniform_scale: float = Field(default=1.0, gt=0)
    dimensions_m: tuple[float, float, float] | None = None
    category: str | None = None
    display_name: str | None = None
    support_type: Literal["floor", "wall", "ceiling", "surface"] | None = None
    quality_overall: int | None = Field(default=None, ge=0, le=100)
    asset_status: Literal["ACTIVE"] | None = None
    visual_footprint_local_m: list[Point2] = Field(default_factory=list)
    collision_footprint_local_m: list[Point2] = Field(default_factory=list)
    support_footprint_local_m: list[Point2] = Field(default_factory=list)
    visual_footprint_xy_m: list[Point2] = Field(default_factory=list)
    collision_footprint_xy_m: list[Point2] = Field(default_factory=list)
    support_footprint_xy_m: list[Point2] = Field(default_factory=list)
    layout_reserve_envelope_xy_m: list[Point2] = Field(default_factory=list)
    operational_clearance_polygon_xy_m: list[Point2] = Field(default_factory=list)
    rotated_obb_m: dict[str, Any] = Field(default_factory=dict)
    canonical_front_axis: Literal["+X", "-X", "+Y", "-Y"] | None = None
    world_front_vector_xy: Point2 | None = None
    facing_target_entity_id: str | None = None
    near_entity_id: str | None = None
    near_distance_m: tuple[float, float] | None = None
    relative_to_anchor: (
        Literal[
            "north",
            "south",
            "east",
            "west",
            "north_east",
            "north_west",
            "south_east",
            "south_west",
        ]
        | None
    ) = None
    functional_front_semantics: (
        Literal["seating_gaze", "bed_foot", "operation_side", "screen_normal"] | None
    ) = None
    functional_front_source: (
        Literal[
            "geometry_backrest_verified",
            "geometry_headboard_verified",
            "multiview_geometry_consensus",
            "multiview_affordance_consensus",
        ]
        | None
    ) = None
    functional_front_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    functional_front_evidence: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_geometry(self) -> MetricEntityLayout:
        if not all(math.isfinite(value) for value in self.center_xy_m):
            raise ValueError("metric entity center must be finite")
        if not math.isfinite(self.yaw_deg):
            raise ValueError("metric entity yaw must be finite")
        if not math.isfinite(self.base_elevation_m):
            raise ValueError("metric entity base elevation must be finite")
        if not all(math.isfinite(value) and value > 0 for value in self.footprint_m):
            raise ValueError("metric entity footprint must be finite and positive")
        _polygon(self.zone_polygon_xy_m, label=f"metric entity zone {self.entity_id}")
        if self.dimensions_m is not None and any(
            not math.isfinite(value) or value <= 0 for value in self.dimensions_m
        ):
            raise ValueError("metric entity dimensions must be finite and positive")
        if self.world_front_vector_xy is not None:
            if not all(math.isfinite(value) for value in self.world_front_vector_xy):
                raise ValueError("world front vector must be finite")
            length = math.hypot(*self.world_front_vector_xy)
            if abs(length - 1.0) > 1.0e-6:
                raise ValueError("world front vector must be unit length")
        if (self.near_distance_m or self.relative_to_anchor) and not self.near_entity_id:
            raise ValueError("metric relation constraints require near_entity_id")
        if self.near_distance_m and (
            self.near_distance_m[0] < 0
            or self.near_distance_m[1] <= 0
            or self.near_distance_m[1] < self.near_distance_m[0]
        ):
            raise ValueError("metric near-distance range is invalid")
        functional_values = (
            self.functional_front_semantics,
            self.functional_front_source,
            self.functional_front_confidence,
        )
        if any(value is not None for value in functional_values):
            if not all(value is not None for value in functional_values):
                raise ValueError("functional-front certificate fields must be complete")
            if self.canonical_front_axis is None or self.world_front_vector_xy is None:
                raise ValueError("functional-front certificate requires a canonical axis")
            if (self.functional_front_confidence or 0.0) < 0.85:
                raise ValueError("functional-front confidence must be at least 0.85")
            if not self.functional_front_evidence:
                raise ValueError("functional-front certificate requires evidence")
        for label, polygon in (
            ("visual local footprint", self.visual_footprint_local_m),
            ("collision local footprint", self.collision_footprint_local_m),
            ("support local footprint", self.support_footprint_local_m),
            ("visual world footprint", self.visual_footprint_xy_m),
            ("collision world footprint", self.collision_footprint_xy_m),
            ("support world footprint", self.support_footprint_xy_m),
            ("layout reserve envelope", self.layout_reserve_envelope_xy_m),
            ("operational clearance", self.operational_clearance_polygon_xy_m),
        ):
            if polygon:
                _polygon(polygon, label=f"{self.entity_id} {label}")
        return self


class MetricKeepOutRegion(_StrictModel):
    region_id: str
    kind: Literal["door", "window"]
    polygon_xy_m: list[Point2] = Field(min_length=3)

    @model_validator(mode="after")
    def validate_polygon(self) -> MetricKeepOutRegion:
        _polygon(self.polygon_xy_m, label=f"metric keep-out {self.region_id}")
        return self


class AlongWallSequenceConstraint(_StrictModel):
    constraint_id: str
    entity_ids: list[str] = Field(min_length=2)
    wall: Literal["north", "south", "east", "west"]
    order: Literal["increasing", "decreasing"] = "increasing"
    maximum_gap_m: float = Field(default=0.45, ge=0)
    maximum_wall_offset_m: float = Field(default=0.20, ge=0)


class RadialSeatingConstraint(_StrictModel):
    constraint_id: str
    table_id: str
    chair_ids: list[str] = Field(min_length=1)
    minimum_radius_m: float = Field(gt=0)
    maximum_radius_m: float = Field(gt=0)
    maximum_facing_error_deg: float = Field(default=25.0, ge=0, le=180)
    pull_out_clearance_m: float = Field(default=0.65, ge=0)
    forward_axis_local: Literal["+x", "+y", "-x", "-y"] = "+y"

    @model_validator(mode="after")
    def validate_radius(self) -> RadialSeatingConstraint:
        if self.maximum_radius_m < self.minimum_radius_m:
            raise ValueError("maximum seating radius must be >= minimum seating radius")
        return self


class NaturalPerturbationPolicy(_StrictModel):
    enabled: bool = False
    seed: int = 0
    translation_std_m: float = Field(default=0.025, ge=0)
    translation_max_m: float = Field(default=0.06, ge=0)
    yaw_std_deg: float = Field(default=1.5, ge=0)
    yaw_max_deg: float = Field(default=4.0, ge=0)
    maximum_attempts: int = Field(default=24, ge=1, le=512)


class MetricLayoutSpec(_StrictModel):
    schema_version: Literal["1.0", "2.0"] = "1.0"
    coordinate_system: Literal["room_center_xy_metres_x_east_y_north"] = (
        "room_center_xy_metres_x_east_y_north"
    )
    source_blueprint: str
    source_blueprint_sha256: str
    source_hints_sha256: str
    room_dimensions_m: tuple[float, float, float]
    room_polygon_mode: Literal["blueprint_outline", "dimensions_box"] = "blueprint_outline"
    room_polygon_xy_m: list[Point2] = Field(min_length=3)
    zones: list[MetricZone] = Field(min_length=1)
    entities: list[MetricEntityLayout] = Field(min_length=1)
    keep_out_regions: list[MetricKeepOutRegion] = Field(default_factory=list)
    route_width_m: float = Field(default=1.2, ge=1.2)
    route_polygon_xy_m: list[Point2] = Field(min_length=3)
    robot_start_xy_m: Point2
    along_wall_sequences: list[AlongWallSequenceConstraint] = Field(default_factory=list)
    radial_seating: list[RadialSeatingConstraint] = Field(default_factory=list)
    footprint_tolerance_m: float = Field(default=0.12, ge=0, le=0.5)
    footprint_validation_mode: Literal["target", "maximum_envelope"] = "target"
    require_oriented_footprint_checks: Literal[True] = True
    require_no_furniture_overlap: Literal[True] = True
    require_route_clearance: Literal[True] = True
    natural_perturbation: NaturalPerturbationPolicy = Field(
        default_factory=NaturalPerturbationPolicy
    )
    asset_descriptor_index: str | None = None
    asset_selection_path: str | None = None
    asset_selection_sha256: str | None = None
    layout_truth_sha256: str | None = None
    room_shell_source: Literal["metric_layout_spec"] | None = None
    furniture_agent_pose_authority: Literal["none"] | None = None
    coordinate_solver: str | None = None
    asset_reselection_count: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_references(self) -> MetricLayoutSpec:
        if any(value <= 0 or not math.isfinite(value) for value in self.room_dimensions_m):
            raise ValueError("room_dimensions_m must be finite and positive")
        room = _polygon(self.room_polygon_xy_m, label="metric room polygon")
        route = _polygon(self.route_polygon_xy_m, label="metric route polygon")
        if not room.buffer(1.0e-6).covers(route):
            raise ValueError("metric route polygon must remain inside the room")
        if not route.buffer(1.0e-6).covers(Point(self.robot_start_xy_m)):
            raise ValueError("metric robot start must lie on the route polygon")
        zone_ids = [zone.zone_id for zone in self.zones]
        if len(zone_ids) != len(set(zone_ids)):
            raise ValueError("metric zone IDs must be unique")
        zone_by_id = {zone.zone_id: zone for zone in self.zones}
        entity_ids = [entity.entity_id for entity in self.entities]
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError("metric entity IDs must be unique")
        known = set(entity_ids)
        if unknown := {entity.zone_id for entity in self.entities} - set(zone_by_id):
            raise ValueError(f"metric entities reference unknown zones: {sorted(unknown)}")
        for entity in self.entities:
            declared_zone = Polygon(zone_by_id[entity.zone_id].polygon_xy_m)
            entity_zone = Polygon(entity.zone_polygon_xy_m)
            if not declared_zone.equals_exact(entity_zone, tolerance=1.0e-8):
                raise ValueError(f"{entity.entity_id}: entity zone polygon differs from zone")
        if unknown := {
            entity.parent_entity_id
            for entity in self.entities
            if entity.parent_entity_id and entity.parent_entity_id not in known
        }:
            raise ValueError(f"metric entity parents are unknown: {sorted(unknown)}")
        if unknown := {
            entity.facing_target_entity_id
            for entity in self.entities
            if entity.facing_target_entity_id and entity.facing_target_entity_id not in known
        }:
            raise ValueError(f"metric entity facing targets are unknown: {sorted(unknown)}")
        if unknown := {
            entity.near_entity_id
            for entity in self.entities
            if entity.near_entity_id and entity.near_entity_id not in known
        }:
            raise ValueError(f"metric entity near targets are unknown: {sorted(unknown)}")
        if unknown := {
            entity_id
            for constraint in self.along_wall_sequences
            for entity_id in constraint.entity_ids
            if entity_id not in known
        }:
            raise ValueError(
                f"along-wall constraints reference unknown entities: {sorted(unknown)}"
            )
        if unknown := {
            entity_id
            for constraint in self.radial_seating
            for entity_id in [constraint.table_id, *constraint.chair_ids]
            if entity_id not in known
        }:
            raise ValueError(
                f"radial seating constraints reference unknown entities: {sorted(unknown)}"
            )
        if self.schema_version == "2.0":
            if not self.asset_descriptor_index:
                raise ValueError("asset-first metric layout requires asset_descriptor_index")
            if not self.asset_selection_path or not self.asset_selection_sha256:
                raise ValueError(
                    "asset-first metric layout requires frozen asset selection identity"
                )
            if self.room_shell_source != "metric_layout_spec":
                raise ValueError("asset-first room shell must be sourced from metric_layout_spec")
            if self.furniture_agent_pose_authority != "none":
                raise ValueError(
                    "Furniture Agent cannot own coordinates or yaw in asset-first layouts"
                )
            if not self.coordinate_solver:
                raise ValueError(
                    "asset-first metric layout requires a deterministic coordinate solver"
                )
            front_aware = "front_aware" in self.coordinate_solver
            for entity in self.entities:
                missing_fields = [
                    name
                    for name, value in (
                        ("asset_id", entity.asset_id),
                        ("asset_sha256", entity.asset_sha256),
                        ("asset_descriptor_ref", entity.asset_descriptor_ref),
                        ("dimensions_m", entity.dimensions_m),
                        ("category", entity.category),
                        ("display_name", entity.display_name),
                        ("support_type", entity.support_type),
                        ("quality_overall", entity.quality_overall),
                        ("asset_status", entity.asset_status),
                        ("visual_footprint_local_m", entity.visual_footprint_local_m),
                        ("collision_footprint_local_m", entity.collision_footprint_local_m),
                        ("support_footprint_local_m", entity.support_footprint_local_m),
                        ("visual_footprint_xy_m", entity.visual_footprint_xy_m),
                        ("collision_footprint_xy_m", entity.collision_footprint_xy_m),
                        ("support_footprint_xy_m", entity.support_footprint_xy_m),
                        ("layout_reserve_envelope_xy_m", entity.layout_reserve_envelope_xy_m),
                        ("rotated_obb_m", entity.rotated_obb_m),
                    )
                    if value is None or value == [] or value == {}
                ]
                if missing_fields:
                    raise ValueError(
                        f"{entity.entity_id}: asset-first binding is incomplete: {missing_fields}"
                    )
                if not entity.asset_locked:
                    raise ValueError(f"{entity.entity_id}: asset binding is not locked")
                if entity.asset_status != "ACTIVE":
                    raise ValueError(f"{entity.entity_id}: selected asset is not ACTIVE")
                direction_sensitive = definition_for_category(
                    entity.category or "unknown"
                ).functional_semantics not in {"none", "unknown"}
                front_required = bool(
                    entity.facing_target_entity_id
                    or entity.functional_front_semantics
                    or direction_sensitive
                )
                if front_aware and front_required and (
                    entity.canonical_front_axis is None or entity.world_front_vector_xy is None
                ):
                    raise ValueError(
                        f"{entity.entity_id}: directional placement requires certified front fields"
                    )
        return self

    @property
    def entity_by_id(self) -> dict[str, MetricEntityLayout]:
        return {entity.entity_id: entity for entity in self.entities}


class MetricLayoutValidation(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    passed: bool
    failures: list[str] = Field(default_factory=list)
    entity_footprints_xy_m: dict[str, list[Point2]] = Field(default_factory=dict)
    pull_out_polygons_xy_m: dict[str, list[Point2]] = Field(default_factory=dict)
    perturbation_applied: bool = False
    perturbation_attempt: int | None = None


class MetricBlueprintClient(Protocol):
    def analyze_image(self, source: Path, prompt: str) -> str: ...


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_sha256(value: Any) -> str:
    return _sha256_bytes(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )


def _parse_object(text: str) -> dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("Metric Layout Agent returned no JSON object")
    value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("Metric Layout Agent output must be a JSON object")
    return value


def _room_dimensions(context_config: dict[str, Any]) -> tuple[float, float, float]:
    value = context_config.get("room_dimensions_m")
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("metric_layout requires scene_config.room_dimensions_m=[x,y,z]")
    result = (float(value[0]), float(value[1]), float(value[2]))
    if any(not math.isfinite(item) or item <= 0 for item in result):
        raise ValueError("metric layout room dimensions must be finite and positive")
    return result


def _entity_footprint(entity: dict[str, Any]) -> Point2:
    attributes = entity.get("attributes") or {}
    for key in ("footprint_m", "dimensions_m", "target_dimensions_m", "expected_dimensions_m"):
        value = attributes.get(key)
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            result = float(value[0]), float(value[1])
            if all(math.isfinite(item) and item > 0 for item in result):
                return result
    raise ValueError(f"{entity.get('entity_id')}:metric_layout_requires_footprint_m")


def _parent_id(entity: dict[str, Any], known: set[str]) -> str | None:
    attributes = entity.get("attributes") or {}
    dependencies = attributes.get("depends_on") or []
    for dependency in dependencies if isinstance(dependencies, list) else []:
        candidate = str(dependency)
        if candidate in known:
            return candidate
    return None


BlueprintBounds = tuple[float, float, float, float]


def _uv_to_xy(
    point: Point2,
    dimensions: tuple[float, float, float],
    source_bounds: BlueprintBounds = (0.0, 0.0, 1.0, 1.0),
) -> Point2:
    min_u, min_v, max_u, max_v = source_bounds
    span_u = max_u - min_u
    span_v = max_v - min_v
    if span_u <= 1.0e-9 or span_v <= 1.0e-9:
        raise ValueError("blueprint room outline must have non-zero width and height")
    normalized_u = (float(point[0]) - min_u) / span_u
    normalized_v = (float(point[1]) - min_v) / span_v
    return (
        (normalized_u - 0.5) * dimensions[0],
        (0.5 - normalized_v) * dimensions[1],
    )


def _metric_polygon(
    points: list[Point2],
    dimensions: tuple[float, float, float],
    source_bounds: BlueprintBounds = (0.0, 0.0, 1.0, 1.0),
) -> list[Point2]:
    return [_uv_to_xy(point, dimensions, source_bounds) for point in points]


def oriented_footprint(
    center_xy_m: Point2,
    footprint_m: Point2,
    yaw_deg: float,
) -> Polygon:
    half_x, half_y = float(footprint_m[0]) / 2.0, float(footprint_m[1]) / 2.0
    shape = box(-half_x, -half_y, half_x, half_y)
    shape = affinity.rotate(shape, float(yaw_deg), origin=(0.0, 0.0))
    return affinity.translate(shape, xoff=float(center_xy_m[0]), yoff=float(center_xy_m[1]))


def _closest_wall(center: Point2, room: Polygon) -> Literal["north", "south", "east", "west"]:
    min_x, min_y, max_x, max_y = room.bounds
    distances: dict[Literal["north", "south", "east", "west"], float] = {
        "north": abs(max_y - center[1]),
        "south": abs(center[1] - min_y),
        "east": abs(max_x - center[0]),
        "west": abs(center[0] - min_x),
    }
    return min(distances, key=distances.get)  # type: ignore[arg-type]


def _infer_along_wall_constraints(
    entities: list[MetricEntityLayout], room: Polygon
) -> list[AlongWallSequenceConstraint]:
    role_markers = {
        "counter": ("counter", "bar"),
        "refrigerator": ("refrigerator", "fridge"),
        "beverage_cabinet": ("beverage_cabinet", "drink_cabinet", "beverage_cooler"),
    }
    selected: dict[str, MetricEntityLayout] = {}
    for role, markers in role_markers.items():
        matches = [
            entity
            for entity in entities
            if any(marker in entity.entity_id.casefold() for marker in markers)
        ]
        if matches:
            selected[role] = matches[0]
    if len(selected) != 3:
        return []
    values = list(selected.values())
    walls = [_closest_wall(entity.center_xy_m, room) for entity in values]
    if len(set(walls)) != 1:
        return []
    wall = walls[0]
    tangent_axis = 0 if wall in {"north", "south"} else 1
    ordered = sorted(values, key=lambda entity: entity.center_xy_m[tangent_axis])
    return [
        AlongWallSequenceConstraint(
            constraint_id="blueprint-counter-fridge-beverage-cabinet-order",
            entity_ids=[entity.entity_id for entity in ordered],
            wall=wall,
        )
    ]


def _infer_radial_seating_constraints(
    entities: list[MetricEntityLayout],
) -> list[RadialSeatingConstraint]:
    tables = [
        entity
        for entity in entities
        if any(marker in entity.entity_id.casefold() for marker in ("table", "desk"))
        and entity.parent_entity_id is None
    ]
    chairs = [
        entity
        for entity in entities
        if any(marker in entity.entity_id.casefold() for marker in ("chair", "stool", "seat"))
        and entity.parent_entity_id is None
    ]
    grouped: dict[str, list[MetricEntityLayout]] = {table.entity_id: [] for table in tables}
    for chair in chairs:
        candidates = [table for table in tables if table.zone_id == chair.zone_id] or tables
        if not candidates:
            continue
        table = min(
            candidates,
            key=lambda item: math.dist(chair.center_xy_m, item.center_xy_m),
        )
        grouped[table.entity_id].append(chair)
    result: list[RadialSeatingConstraint] = []
    by_id = {entity.entity_id: entity for entity in entities}
    for table_id, assigned in grouped.items():
        if not assigned:
            continue
        table = by_id[table_id]
        radii = [math.dist(chair.center_xy_m, table.center_xy_m) for chair in assigned]
        result.append(
            RadialSeatingConstraint(
                constraint_id=f"blueprint-seating-around-{table_id}",
                table_id=table_id,
                chair_ids=[chair.entity_id for chair in assigned],
                minimum_radius_m=max(0.25, min(radii) - 0.12),
                maximum_radius_m=max(radii) + 0.12,
            )
        )
    return result


def _translation_offsets(step_m: float, maximum_m: float) -> list[Point2]:
    if step_m <= 0 or maximum_m < 0:
        raise ValueError("metric solver translation step/radius must be positive")
    cells = int(math.ceil(maximum_m / step_m))
    offsets = {
        (round(ix * step_m, 9), round(iy * step_m, 9))
        for ix in range(-cells, cells + 1)
        for iy in range(-cells, cells + 1)
        if math.hypot(ix * step_m, iy * step_m) <= maximum_m + 1.0e-9
    }
    return sorted(
        offsets,
        key=lambda item: (
            item[0] * item[0] + item[1] * item[1],
            abs(item[1]),
            abs(item[0]),
            item[1],
            item[0],
        ),
    )


def _yaw_facing_target(
    center: Point2,
    target: Point2,
    forward_axis: Literal["+x", "+y", "-x", "-y"],
) -> float:
    target_angle = math.degrees(math.atan2(target[1] - center[1], target[0] - center[0]))
    local_angle = {"+x": 0.0, "+y": 90.0, "-x": 180.0, "-y": -90.0}[forward_axis]
    return ((target_angle - local_angle + 180.0) % 360.0) - 180.0


def _solve_metric_entities(
    entities: list[MetricEntityLayout],
    room: Polygon,
    keep_outs: list[MetricKeepOutRegion],
    seating: list[RadialSeatingConstraint],
    *,
    translation_step_m: float,
    maximum_displacement_m: float,
) -> list[MetricEntityLayout]:
    """Project blueprint poses minimally into the collision-free metric feasible set."""

    by_id = {entity.entity_id: entity for entity in entities}
    seating_by_chair = {
        chair_id: constraint for constraint in seating for chair_id in constraint.chair_ids
    }
    keep_out_shapes = [Polygon(region.polygon_xy_m) for region in keep_outs]
    offsets = _translation_offsets(translation_step_m, maximum_displacement_m)
    solved: dict[str, MetricEntityLayout] = {}
    solved_shapes: dict[str, Polygon] = {}
    reserved_pull_outs: dict[str, Polygon] = {}

    roots = [
        entity for entity in entities if entity.parent_entity_id is None and entity.mount == "FLOOR"
    ]
    table_ids = {constraint.table_id for constraint in seating}

    def placement_priority(entity: MetricEntityLayout) -> int:
        raw_shape = oriented_footprint(entity.center_xy_m, entity.footprint_m, entity.yaw_deg)
        raw_outside_feasible_area = not room.buffer(1.0e-6).covers(raw_shape) or any(
            raw_shape.intersects(region) for region in keep_out_shapes
        )
        if raw_outside_feasible_area and entity.entity_id not in seating_by_chair:
            return 0
        if entity.entity_id in table_ids:
            return 1
        if entity.entity_id in seating_by_chair:
            return 2
        return 3

    roots.sort(key=placement_priority)
    for entity in roots:
        seating_constraint = seating_by_chair.get(entity.entity_id)
        yaw = entity.yaw_deg
        if seating_constraint is not None:
            table = solved.get(seating_constraint.table_id) or by_id.get(
                seating_constraint.table_id
            )
            if table is None:
                raise ValueError(
                    f"{entity.entity_id}:metric_solver_missing_table:{seating_constraint.table_id}"
                )
            yaw = _yaw_facing_target(
                entity.center_xy_m,
                table.center_xy_m,
                seating_constraint.forward_axis_local,
            )

        selected: MetricEntityLayout | None = None
        selected_shape: Polygon | None = None
        selected_pull_out: Polygon | None = None
        for offset_x, offset_y in offsets:
            center = (
                entity.center_xy_m[0] + offset_x,
                entity.center_xy_m[1] + offset_y,
            )
            candidate_yaw = yaw
            if seating_constraint is not None:
                table = (
                    solved.get(seating_constraint.table_id) or by_id[seating_constraint.table_id]
                )
                candidate_yaw = _yaw_facing_target(
                    center,
                    table.center_xy_m,
                    seating_constraint.forward_axis_local,
                )
            shape = oriented_footprint(center, entity.footprint_m, candidate_yaw)
            if not room.buffer(1.0e-6).covers(shape):
                continue
            if any(shape.intersects(region) for region in keep_out_shapes):
                continue
            if any(shape.intersection(other).area > 1.0e-8 for other in solved_shapes.values()):
                continue
            if any(
                shape.intersection(pull_out).area > 1.0e-8
                for pull_out in reserved_pull_outs.values()
            ):
                continue
            candidate_pull_out: Polygon | None = None
            if seating_constraint is not None:
                yaw_radians = math.radians(candidate_yaw)
                forward = {
                    "+x": (math.cos(yaw_radians), math.sin(yaw_radians)),
                    "+y": (-math.sin(yaw_radians), math.cos(yaw_radians)),
                    "-x": (-math.cos(yaw_radians), -math.sin(yaw_radians)),
                    "-y": (math.sin(yaw_radians), -math.cos(yaw_radians)),
                }[seating_constraint.forward_axis_local]
                pull_size = (
                    (
                        seating_constraint.pull_out_clearance_m,
                        entity.footprint_m[1],
                    )
                    if seating_constraint.forward_axis_local in {"+x", "-x"}
                    else (
                        entity.footprint_m[0],
                        seating_constraint.pull_out_clearance_m,
                    )
                )
                pull_center = (
                    center[0] - forward[0] * seating_constraint.pull_out_clearance_m / 2.0,
                    center[1] - forward[1] * seating_constraint.pull_out_clearance_m / 2.0,
                )
                candidate_pull_out = oriented_footprint(
                    pull_center,
                    pull_size,
                    candidate_yaw,
                )
                if not room.buffer(1.0e-6).covers(candidate_pull_out):
                    continue
                if any(
                    candidate_pull_out.intersection(other).area > 1.0e-8
                    for other_id, other in solved_shapes.items()
                    if other_id != seating_constraint.table_id
                ):
                    continue
            selected = entity.model_copy(update={"center_xy_m": center, "yaw_deg": candidate_yaw})
            selected_shape = shape
            selected_pull_out = candidate_pull_out
            break
        if selected is None or selected_shape is None:
            raise ValueError(
                f"{entity.entity_id}:metric_solver_no_feasible_pose_within_"
                f"{maximum_displacement_m:g}m"
            )
        solved[entity.entity_id] = selected
        solved_shapes[entity.entity_id] = selected_shape
        if selected_pull_out is not None:
            reserved_pull_outs[entity.entity_id] = selected_pull_out

    pending = [entity for entity in entities if entity.entity_id not in solved]
    while pending:
        progress = False
        next_pending: list[MetricEntityLayout] = []
        for entity in pending:
            parent_id = entity.parent_entity_id
            if parent_id is None:
                solved[entity.entity_id] = entity
                progress = True
                continue
            solved_parent = solved.get(parent_id)
            raw_parent = by_id.get(parent_id)
            if solved_parent is None or raw_parent is None:
                next_pending.append(entity)
                continue
            yaw_delta = math.radians(solved_parent.yaw_deg - raw_parent.yaw_deg)
            relative_x = entity.center_xy_m[0] - raw_parent.center_xy_m[0]
            relative_y = entity.center_xy_m[1] - raw_parent.center_xy_m[1]
            rotated_x = relative_x * math.cos(yaw_delta) - relative_y * math.sin(yaw_delta)
            rotated_y = relative_x * math.sin(yaw_delta) + relative_y * math.cos(yaw_delta)
            solved[entity.entity_id] = entity.model_copy(
                update={
                    "center_xy_m": (
                        solved_parent.center_xy_m[0] + rotated_x,
                        solved_parent.center_xy_m[1] + rotated_y,
                    ),
                    "yaw_deg": entity.yaw_deg + math.degrees(yaw_delta),
                }
            )
            progress = True
        if not progress:
            unresolved = sorted(entity.entity_id for entity in next_pending)
            raise ValueError(f"metric solver unresolved parent chain: {unresolved}")
        pending = next_pending

    return [solved[entity.entity_id] for entity in entities]


def _expand_metric_zones_to_footprints(
    zones: list[MetricZone],
    entities: list[MetricEntityLayout],
    room: Polygon,
) -> tuple[list[MetricZone], list[MetricEntityLayout]]:
    shapes_by_zone: dict[str, list[Polygon]] = {}
    for entity in entities:
        shapes_by_zone.setdefault(entity.zone_id, []).append(
            oriented_footprint(entity.center_xy_m, entity.footprint_m, entity.yaw_deg)
        )
    expanded: list[MetricZone] = []
    for zone in zones:
        geometry = unary_union(
            [Polygon(zone.polygon_xy_m), *shapes_by_zone.get(zone.zone_id, [])]
        ).convex_hull
        geometry = geometry.buffer(0.01, join_style="mitre").intersection(room)
        if geometry.is_empty:
            raise ValueError(f"metric zone became empty after room clipping: {zone.zone_id}")
        if not isinstance(geometry, Polygon):
            geometry = geometry.convex_hull
        expanded.append(
            zone.model_copy(
                update={
                    "polygon_xy_m": [
                        (float(x), float(y)) for x, y in list(geometry.exterior.coords)[:-1]
                    ]
                }
            )
        )
    expanded_by_id = {zone.zone_id: zone for zone in expanded}
    return expanded, [
        entity.model_copy(update={"zone_polygon_xy_m": expanded_by_id[entity.zone_id].polygon_xy_m})
        for entity in entities
    ]


def _solve_metric_route(
    raw_points: list[Point2],
    raw_robot_start: Point2,
    room: Polygon,
    furniture: list[Polygon],
    route_width_m: float,
    *,
    grid_step_m: float,
) -> tuple[Polygon, Point2]:
    if grid_step_m <= 0:
        raise ValueError("metric route grid step must be positive")
    half_width = route_width_m / 2.0
    clearance = 0.01
    safe_room = room.buffer(-(half_width + clearance), join_style="mitre")
    if safe_room.is_empty:
        raise ValueError("room is too small for the required metric route width")
    furniture_union = unary_union(furniture)
    blocked = unary_union(
        [shape.buffer(half_width + clearance, join_style="mitre") for shape in furniture]
    )
    raw_line = LineString(raw_points)
    min_x, min_y, max_x, max_y = room.bounds
    count_x = int(math.floor((max_x - min_x) / grid_step_m)) + 1
    count_y = int(math.floor((max_y - min_y) / grid_step_m)) + 1
    nodes: dict[tuple[int, int], Point2] = {}
    for ix in range(count_x + 1):
        x = min_x + ix * grid_step_m
        for iy in range(count_y + 1):
            y = min_y + iy * grid_step_m
            point = Point(x, y)
            if safe_room.covers(point) and not blocked.covers(point):
                nodes[(ix, iy)] = (float(x), float(y))
    if not nodes:
        raise ValueError("metric route solver found no traversable grid nodes")

    def nearest_node(point: Point2) -> tuple[int, int]:
        return min(
            nodes,
            key=lambda key: (
                (nodes[key][0] - point[0]) ** 2 + (nodes[key][1] - point[1]) ** 2,
                key,
            ),
        )

    def segment_is_clear(start: Point2, end: Point2) -> bool:
        corridor = LineString([start, end]).buffer(
            half_width,
            cap_style="flat",
            join_style="round",
        )
        return room.buffer(1.0e-6).covers(corridor) and not corridor.intersects(furniture_union)

    neighbor_steps = [
        (-1, -1),
        (-1, 0),
        (-1, 1),
        (0, -1),
        (0, 1),
        (1, -1),
        (1, 0),
        (1, 1),
    ]

    def find_path(start: tuple[int, int], goal: tuple[int, int]) -> list[Point2]:
        queue: list[tuple[float, float, tuple[int, int]]] = [(0.0, 0.0, start)]
        came_from: dict[tuple[int, int], tuple[int, int]] = {}
        cost = {start: 0.0}
        while queue:
            _priority, current_cost, current = heapq.heappop(queue)
            if current_cost > cost.get(current, math.inf) + 1.0e-12:
                continue
            if current == goal:
                break
            for dx, dy in neighbor_steps:
                neighbor = (current[0] + dx, current[1] + dy)
                if neighbor not in nodes:
                    continue
                start_xy = nodes[current]
                end_xy = nodes[neighbor]
                if not segment_is_clear(start_xy, end_xy):
                    continue
                length = math.dist(start_xy, end_xy)
                deviation = Point(end_xy).distance(raw_line)
                next_cost = current_cost + length * (1.0 + 0.35 * deviation)
                if next_cost + 1.0e-12 >= cost.get(neighbor, math.inf):
                    continue
                cost[neighbor] = next_cost
                came_from[neighbor] = current
                heuristic = math.dist(end_xy, nodes[goal])
                heapq.heappush(
                    queue,
                    (next_cost + heuristic, next_cost, neighbor),
                )
        if goal not in cost:
            raise ValueError("metric route solver could not connect blueprint waypoints")
        keys = [goal]
        while keys[-1] != start:
            keys.append(came_from[keys[-1]])
        keys.reverse()
        return [nodes[key] for key in keys]

    robot_node = nearest_node(raw_robot_start)
    reachable = {robot_node}
    frontier = [robot_node]
    while frontier:
        current = frontier.pop()
        for dx, dy in neighbor_steps:
            neighbor = (current[0] + dx, current[1] + dy)
            if neighbor in reachable or neighbor not in nodes:
                continue
            if not segment_is_clear(nodes[current], nodes[neighbor]):
                continue
            reachable.add(neighbor)
            frontier.append(neighbor)

    def nearest_reachable_node(point: Point2) -> tuple[int, int]:
        return min(
            reachable,
            key=lambda key: (
                (nodes[key][0] - point[0]) ** 2 + (nodes[key][1] - point[1]) ** 2,
                key,
            ),
        )

    waypoint_nodes = [
        nearest_reachable_node(raw_points[0]),
        robot_node,
        nearest_reachable_node(raw_points[-1]),
    ]

    def simplify_path(path: list[Point2]) -> list[Point2]:
        simplified: list[Point2] = []
        cursor = 0
        while cursor < len(path):
            simplified.append(path[cursor])
            if cursor == len(path) - 1:
                break
            next_cursor = cursor + 1
            for candidate in range(len(path) - 1, cursor, -1):
                if segment_is_clear(path[cursor], path[candidate]):
                    next_cursor = candidate
                    break
            cursor = next_cursor
        return simplified

    route_points: list[Point2] = []
    for start, goal in zip(waypoint_nodes, waypoint_nodes[1:], strict=False):
        segment = simplify_path(find_path(start, goal))
        route_points.extend(segment if not route_points else segment[1:])

    route = LineString(route_points).buffer(
        half_width,
        cap_style="flat",
        join_style="round",
    )
    if route.is_empty or not isinstance(route, Polygon):
        raise ValueError("metric route solver did not produce one valid polygon")
    if not room.buffer(1.0e-6).covers(route):
        raise ValueError("metric route solver produced an out-of-room corridor")
    if any(route.intersects(shape) for shape in furniture):
        raise ValueError("metric route solver produced a furniture intersection")
    return route, nodes[waypoint_nodes[1]]


def compile_metric_layout_spec(
    *,
    blueprint_path: Path,
    hints: BlueprintMetricHints,
    task: dict[str, Any],
    context_config: dict[str, Any],
) -> MetricLayoutSpec:
    layout_config = context_config.get("metric_layout") or {}
    if not isinstance(layout_config, dict):
        raise ValueError("scene_config.metric_layout must be an object")
    dimensions = _room_dimensions(context_config)
    room_outline_uv = _polygon(hints.room_outline_uv, label="blueprint room outline")
    source_bounds: BlueprintBounds = room_outline_uv.bounds
    room_polygon_mode_value = str(layout_config.get("room_polygon_mode", "blueprint_outline"))
    if room_polygon_mode_value not in {"blueprint_outline", "dimensions_box"}:
        raise ValueError(
            "metric_layout.room_polygon_mode must be blueprint_outline or dimensions_box"
        )
    room_polygon_mode = cast(
        Literal["blueprint_outline", "dimensions_box"], room_polygon_mode_value
    )
    if room_polygon_mode == "dimensions_box":
        room_polygon = box(
            -dimensions[0] / 2.0,
            -dimensions[1] / 2.0,
            dimensions[0] / 2.0,
            dimensions[1] / 2.0,
        )
    elif room_polygon_mode == "blueprint_outline":
        room_polygon = _polygon(
            _metric_polygon(hints.room_outline_uv, dimensions, source_bounds),
            label="metric room outline",
        )
    zones = [
        MetricZone(
            zone_id=zone.zone_id,
            polygon_xy_m=_metric_polygon(zone.polygon_uv, dimensions, source_bounds),
        )
        for zone in hints.zones
    ]
    zone_by_id = {zone.zone_id: zone for zone in zones}
    task_entities = [
        entity
        for entity in task.get("entities") or []
        if isinstance(entity, dict)
        and entity.get("entity_id")
        and str(entity.get("role") or "").upper() not in {"REGION", "ROBOT"}
    ]
    known = {str(entity["entity_id"]) for entity in task_entities}
    hint_by_id = {hint.entity_id: hint for hint in hints.entities}
    missing = known - set(hint_by_id)
    unknown = set(hint_by_id) - known
    if missing:
        raise ValueError(f"Metric Layout Agent omitted task entities: {sorted(missing)}")
    if unknown:
        raise ValueError(f"Metric Layout Agent invented task entities: {sorted(unknown)}")
    entities: list[MetricEntityLayout] = []
    for task_entity in task_entities:
        entity_id = str(task_entity["entity_id"])
        hint = hint_by_id[entity_id]
        zone = zone_by_id[hint.zone_id]
        attributes = task_entity.get("attributes") or {}
        mount = str(attributes.get("mount") or "FLOOR").upper()
        parent = _parent_id(task_entity, known)
        entities.append(
            MetricEntityLayout(
                entity_id=entity_id,
                center_xy_m=_uv_to_xy(hint.center_uv, dimensions, source_bounds),
                yaw_deg=hint.yaw_deg,
                footprint_m=_entity_footprint(task_entity),
                zone_id=hint.zone_id,
                zone_polygon_xy_m=zone.polygon_xy_m,
                parent_entity_id=parent,
                mount=mount,
                allow_natural_perturbation=(mount == "FLOOR" and parent is None),
            )
        )
    keep_outs = [
        MetricKeepOutRegion(
            region_id=opening.opening_id,
            kind=opening.kind,
            polygon_xy_m=_metric_polygon(opening.keep_out_polygon_uv, dimensions, source_bounds),
        )
        for opening in hints.openings
    ]
    for kind in ("door", "window"):
        minimum = int(layout_config.get(f"minimum_{kind}_keepouts", 0))
        observed = sum(region.kind == kind for region in keep_outs)
        if observed < minimum:
            raise ValueError(
                f"blueprint metric layout requires at least {minimum} {kind} keep-outs; "
                f"observed {observed}"
            )
    along_wall_values = layout_config.get("along_wall_sequences") or []
    radial_values = layout_config.get("radial_seating") or []
    along_wall = [AlongWallSequenceConstraint.model_validate(value) for value in along_wall_values]
    radial = [RadialSeatingConstraint.model_validate(value) for value in radial_values]
    infer_relations = bool(layout_config.get("infer_metric_relations", True))
    solver_seating = radial or (
        _infer_radial_seating_constraints(entities) if infer_relations else []
    )
    entities = _solve_metric_entities(
        entities,
        room_polygon,
        keep_outs,
        solver_seating,
        translation_step_m=float(layout_config.get("solver_grid_step_m", 0.025)),
        maximum_displacement_m=float(layout_config.get("solver_max_displacement_m", 0.75)),
    )
    zones, entities = _expand_metric_zones_to_footprints(zones, entities, room_polygon)
    if infer_relations:
        along_wall = along_wall or _infer_along_wall_constraints(entities, room_polygon)
        radial = radial or _infer_radial_seating_constraints(entities)

    route_width = max(1.2, float(layout_config.get("route_width_m", 1.2)))
    raw_route_points = [
        _uv_to_xy(point, dimensions, source_bounds) for point in hints.route_centerline_uv
    ]
    route_polygon, robot_start = _solve_metric_route(
        raw_route_points,
        _uv_to_xy(hints.robot_start_uv, dimensions, source_bounds),
        room_polygon,
        [
            oriented_footprint(entity.center_xy_m, entity.footprint_m, entity.yaw_deg)
            for entity in entities
            if entity.parent_entity_id is None and entity.mount == "FLOOR"
        ],
        route_width,
        grid_step_m=float(layout_config.get("route_solver_grid_step_m", 0.10)),
    )
    perturbation_value = layout_config.get("natural_perturbation") or {}
    if not isinstance(perturbation_value, dict):
        raise ValueError("metric_layout.natural_perturbation must be an object")
    perturbation = NaturalPerturbationPolicy.model_validate(
        {
            "seed": int(context_config.get("random_layout_seed") or 0),
            **perturbation_value,
        }
    )
    footprint_validation_mode_value = str(layout_config.get("footprint_validation_mode", "target"))
    if footprint_validation_mode_value not in {"target", "maximum_envelope"}:
        raise ValueError(
            "metric_layout.footprint_validation_mode must be target or maximum_envelope"
        )
    footprint_validation_mode = cast(
        Literal["target", "maximum_envelope"], footprint_validation_mode_value
    )
    spec = MetricLayoutSpec(
        source_blueprint=blueprint_path.name,
        source_blueprint_sha256=_sha256_file(blueprint_path),
        source_hints_sha256=_canonical_sha256(hints.model_dump(mode="json")),
        room_dimensions_m=dimensions,
        room_polygon_mode=room_polygon_mode,
        room_polygon_xy_m=list(room_polygon.exterior.coords)[:-1],
        zones=zones,
        entities=entities,
        keep_out_regions=keep_outs,
        route_width_m=route_width,
        route_polygon_xy_m=list(route_polygon.exterior.coords)[:-1],
        robot_start_xy_m=robot_start,
        along_wall_sequences=along_wall,
        radial_seating=radial,
        footprint_tolerance_m=float(layout_config.get("footprint_tolerance_m", 0.12)),
        footprint_validation_mode=footprint_validation_mode,
        natural_perturbation=perturbation,
    )
    validation = validate_metric_layout_footprints(
        spec,
        {
            entity.entity_id: oriented_footprint(
                entity.center_xy_m, entity.footprint_m, entity.yaw_deg
            )
            for entity in entities
        },
    )
    if not validation.passed:
        raise ValueError(
            "blueprint metric layout failed hard checks: " + ";".join(validation.failures)
        )
    return spec


def prepare_metric_layout_spec(
    design_root: Path,
    blueprint_path: Path,
    prompt: str,
    task: dict[str, Any],
    context_config: dict[str, Any],
    *,
    client: MetricBlueprintClient,
) -> tuple[Path, MetricLayoutSpec] | None:
    layout_config = context_config.get("metric_layout") or {}
    if not isinstance(layout_config, dict):
        raise ValueError("scene_config.metric_layout must be an object")
    if not bool(layout_config.get("enabled")):
        return None
    target = design_root / "metric_layout_spec.json"
    hints_path = design_root / "metric_layout_hints.json"
    if target.is_file() and hints_path.is_file():
        existing = MetricLayoutSpec.model_validate_json(target.read_text(encoding="utf-8"))
        expected_entities = {
            str(entity["entity_id"])
            for entity in task.get("entities") or []
            if isinstance(entity, dict)
            and entity.get("entity_id")
            and str(entity.get("role") or "").upper() not in {"REGION", "ROBOT"}
        }
        if existing.source_blueprint_sha256 != _sha256_file(blueprint_path):
            raise ValueError("existing metric layout references a different blueprint")
        if existing.room_dimensions_m != _room_dimensions(context_config):
            raise ValueError("existing metric layout uses different room dimensions")
        if set(existing.entity_by_id) != expected_entities:
            raise ValueError("existing metric layout entity set differs from the frozen task")
        return target, existing
    room_dimensions = _room_dimensions(context_config)
    entities = []
    for entity in task.get("entities") or []:
        if not isinstance(entity, dict) or not entity.get("entity_id"):
            continue
        if str(entity.get("role") or "").upper() in {"REGION", "ROBOT"}:
            continue
        attributes = entity.get("attributes") or {}
        entities.append(
            {
                "entity_id": str(entity["entity_id"]),
                "category": str(entity.get("category") or ""),
                "mount": str(attributes.get("mount") or "FLOOR"),
                "footprint_m": _entity_footprint(entity),
                "depends_on": attributes.get("depends_on") or [],
            }
        )
    analysis_prompt = f"""You are the Metric Layout Agent. Read the frozen top-down blueprint and
return exactly one JSON object with schema_version, room_outline_uv, zones, entities, openings,
route_centerline_uv, and robot_start_uv. All image coordinates are normalized [u,v] where u grows
left-to-right and v grows top-to-bottom. Keep the blueprint's positions and orientation strictly;
do not redesign it. Use every exact entity_id below exactly once and invent none. Each zone has
zone_id and polygon_uv. Each entity has entity_id, center_uv, yaw_deg, and zone_id. Each visible
    door/window has opening_id, kind, and keep_out_polygon_uv large enough for inward operation and
approach. route_centerline_uv must describe the clear robot aisle shown by the drawing; place the
centerline beside source/destination approach faces rather than through furniture. robot_start_uv
must be on that aisle. Do not output metres: RoboHouseGen will scale the drawing deterministically
to the declared {room_dimensions[0]:g} m by {room_dimensions[1]:g} m room and buffer the route to
exactly {max(1.2, float(layout_config.get("route_width_m", 1.2))):g} m.

Exact task entities and declared footprints:
{json.dumps(entities, ensure_ascii=False, indent=2)}

Original design request:
{prompt}
"""
    explicit_hints = layout_config.get("blueprint_hints")
    if explicit_hints is not None:
        hints = BlueprintMetricHints.model_validate(explicit_hints)
    elif hints_path.is_file():
        hints = BlueprintMetricHints.model_validate_json(hints_path.read_text(encoding="utf-8"))
    else:
        hints = BlueprintMetricHints.model_validate(
            _parse_object(client.analyze_image(blueprint_path, analysis_prompt))
        )
    atomic_write_text(hints_path, hints.model_dump_json(indent=2) + "\n")
    spec = compile_metric_layout_spec(
        blueprint_path=blueprint_path,
        hints=hints,
        task=task,
        context_config=context_config,
    )
    atomic_write_text(target, spec.model_dump_json(indent=2) + "\n")
    return target, spec


def validate_metric_layout_footprints(
    spec: MetricLayoutSpec,
    footprints: dict[str, Polygon],
    *,
    center_tolerance_m: float = 0.03,
    perturbation_applied: bool = False,
    perturbation_attempt: int | None = None,
) -> MetricLayoutValidation:
    failures: list[str] = []
    room = Polygon(spec.room_polygon_xy_m)
    route = Polygon(spec.route_polygon_xy_m)
    if not route.buffer(1.0e-6).covers(Point(spec.robot_start_xy_m)):
        failures.append("robot_start:metric_layout_outside_route")
    entity_by_id = spec.entity_by_id
    keep_outs = {region.region_id: Polygon(region.polygon_xy_m) for region in spec.keep_out_regions}
    output_footprints: dict[str, list[Point2]] = {}
    for entity_id, declared in entity_by_id.items():
        shape = footprints.get(entity_id)
        if shape is None:
            failures.append(f"{entity_id}:metric_layout_missing_footprint")
            continue
        output_footprints[entity_id] = [
            (float(x), float(y)) for x, y in list(shape.exterior.coords)[:-1]
        ]
        if not room.buffer(1.0e-6).covers(shape):
            failures.append(f"{entity_id}:metric_layout_outside_room")
        zone = Polygon(declared.zone_polygon_xy_m)
        if not zone.buffer(1.0e-6).covers(shape):
            failures.append(f"{entity_id}:metric_layout_outside_zone:{declared.zone_id}")
        if (
            shape.centroid.distance(
                oriented_footprint(declared.center_xy_m, (0.002, 0.002), 0.0).centroid
            )
            > center_tolerance_m
        ):
            failures.append(f"{entity_id}:metric_layout_center_mismatch")
        if spec.require_route_clearance and shape.intersects(route):
            failures.append(f"{entity_id}:metric_layout_route_intersection")
        for region_id, keep_out in keep_outs.items():
            if shape.intersects(keep_out):
                failures.append(f"{entity_id}:metric_layout_keep_out_intersection:{region_id}")

    root_ids = [
        entity_id
        for entity_id, entity in entity_by_id.items()
        if entity.parent_entity_id is None and entity.mount == "FLOOR" and entity_id in footprints
    ]
    if spec.require_no_furniture_overlap:
        for index, left_id in enumerate(root_ids):
            for right_id in root_ids[index + 1 :]:
                overlap = footprints[left_id].intersection(footprints[right_id]).area
                if overlap > 1.0e-8:
                    failures.append(f"{left_id}:metric_layout_obb_overlap:{right_id}:{overlap:.6f}")

    min_x, min_y, max_x, max_y = room.bounds
    for wall_constraint in spec.along_wall_sequences:
        if any(entity_id not in footprints for entity_id in wall_constraint.entity_ids):
            failures.append(f"semantic_constraint:{wall_constraint.constraint_id}:missing_entity")
            continue
        tangent_axis = 0 if wall_constraint.wall in {"north", "south"} else 1
        ordered = sorted(
            wall_constraint.entity_ids,
            key=lambda entity_id: footprints[entity_id].centroid.coords[0][tangent_axis],
            reverse=wall_constraint.order == "decreasing",
        )
        if ordered != wall_constraint.entity_ids:
            failures.append(f"semantic_constraint:{wall_constraint.constraint_id}:wall_order")
        wall_coordinate = {
            "north": max_y,
            "south": min_y,
            "east": max_x,
            "west": min_x,
        }[wall_constraint.wall]
        for entity_id in wall_constraint.entity_ids:
            shape = footprints[entity_id]
            near_edge = {
                "north": shape.bounds[3],
                "south": shape.bounds[1],
                "east": shape.bounds[2],
                "west": shape.bounds[0],
            }[wall_constraint.wall]
            if abs(wall_coordinate - near_edge) > wall_constraint.maximum_wall_offset_m + 1.0e-6:
                failures.append(
                    f"{entity_id}:semantic_constraint:{wall_constraint.constraint_id}:wall_offset"
                )
        for left_id, right_id in zip(
            wall_constraint.entity_ids,
            wall_constraint.entity_ids[1:],
            strict=False,
        ):
            left_bounds = footprints[left_id].bounds
            right_bounds = footprints[right_id].bounds
            if wall_constraint.order == "increasing":
                gap = right_bounds[tangent_axis] - left_bounds[tangent_axis + 2]
            else:
                gap = left_bounds[tangent_axis] - right_bounds[tangent_axis + 2]
            if gap < -1.0e-8:
                failures.append(
                    f"semantic_constraint:{wall_constraint.constraint_id}:"
                    f"sequence_overlap={gap:.6f}"
                )
            elif gap > wall_constraint.maximum_gap_m + 1.0e-6:
                failures.append(
                    f"semantic_constraint:{wall_constraint.constraint_id}:maximum_gap={gap:.6f}"
                )

    pull_outs: dict[str, list[Point2]] = {}
    for seating_constraint in spec.radial_seating:
        table = footprints.get(seating_constraint.table_id)
        if table is None:
            failures.append(f"semantic_constraint:{seating_constraint.constraint_id}:missing_table")
            continue
        table_center = table.centroid
        for chair_id in seating_constraint.chair_ids:
            chair = footprints.get(chair_id)
            if chair is None:
                failures.append(
                    f"semantic_constraint:{seating_constraint.constraint_id}:missing_chair"
                )
                continue
            chair_center = chair.centroid
            radius = chair_center.distance(table_center)
            if not (
                seating_constraint.minimum_radius_m <= radius <= seating_constraint.maximum_radius_m
            ):
                failures.append(
                    f"{chair_id}:semantic_constraint:{seating_constraint.constraint_id}:"
                    f"radius={radius:.6f}"
                )
            declared = entity_by_id[chair_id]
            yaw = math.radians(declared.yaw_deg)
            axis = seating_constraint.forward_axis_local
            forward = {
                "+x": (math.cos(yaw), math.sin(yaw)),
                "+y": (-math.sin(yaw), math.cos(yaw)),
                "-x": (-math.cos(yaw), -math.sin(yaw)),
                "-y": (math.sin(yaw), -math.cos(yaw)),
            }[axis]
            target = (table_center.x - chair_center.x, table_center.y - chair_center.y)
            norm = math.hypot(*target)
            cosine = (
                (forward[0] * target[0] + forward[1] * target[1]) / norm if norm > 1.0e-9 else -1.0
            )
            angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
            if angle > seating_constraint.maximum_facing_error_deg + 1.0e-6:
                failures.append(
                    f"{chair_id}:semantic_constraint:{seating_constraint.constraint_id}:"
                    f"facing={angle:.6f}"
                )
            pull_size = (
                (seating_constraint.pull_out_clearance_m, declared.footprint_m[1])
                if axis in {"+x", "-x"}
                else (
                    declared.footprint_m[0],
                    seating_constraint.pull_out_clearance_m,
                )
            )
            pull_center = (
                chair_center.x - forward[0] * seating_constraint.pull_out_clearance_m / 2.0,
                chair_center.y - forward[1] * seating_constraint.pull_out_clearance_m / 2.0,
            )
            pull = oriented_footprint(
                pull_center,
                pull_size,
                declared.yaw_deg,
            )
            pull_outs[chair_id] = [(float(x), float(y)) for x, y in list(pull.exterior.coords)[:-1]]
            if not room.covers(pull):
                failures.append(
                    f"{chair_id}:semantic_constraint:{seating_constraint.constraint_id}:"
                    "pull_out_outside_room"
                )
            for other_id in root_ids:
                if other_id in {chair_id, seating_constraint.table_id}:
                    continue
                if pull.intersection(footprints[other_id]).area > 1.0e-8:
                    failures.append(
                        f"{chair_id}:semantic_constraint:{seating_constraint.constraint_id}:"
                        f"pull_out_blocked_by:{other_id}"
                    )

    return MetricLayoutValidation(
        passed=not failures,
        failures=sorted(set(failures)),
        entity_footprints_xy_m=output_footprints,
        pull_out_polygons_xy_m=pull_outs,
        perturbation_applied=perturbation_applied,
        perturbation_attempt=perturbation_attempt,
    )


def perturbed_metric_layouts(spec: MetricLayoutSpec) -> list[tuple[int, MetricLayoutSpec]]:
    policy = spec.natural_perturbation
    if not policy.enabled:
        return []
    generator = random.Random(policy.seed)
    result: list[tuple[int, MetricLayoutSpec]] = []
    entity_by_id = spec.entity_by_id
    for attempt in range(1, policy.maximum_attempts + 1):
        root_delta: dict[str, tuple[float, float, float]] = {}
        updates: dict[str, MetricEntityLayout] = {}
        for entity in spec.entities:
            if entity.allow_natural_perturbation:
                dx = max(
                    -policy.translation_max_m,
                    min(policy.translation_max_m, generator.gauss(0.0, policy.translation_std_m)),
                )
                dy = max(
                    -policy.translation_max_m,
                    min(policy.translation_max_m, generator.gauss(0.0, policy.translation_std_m)),
                )
                dyaw = max(
                    -policy.yaw_max_deg,
                    min(policy.yaw_max_deg, generator.gauss(0.0, policy.yaw_std_deg)),
                )
                root_delta[entity.entity_id] = (dx, dy, dyaw)
                updates[entity.entity_id] = entity.model_copy(
                    update={
                        "center_xy_m": (
                            entity.center_xy_m[0] + dx,
                            entity.center_xy_m[1] + dy,
                        ),
                        "yaw_deg": entity.yaw_deg + dyaw,
                    }
                )
        for entity in spec.entities:
            if entity.entity_id in updates:
                continue
            root_id = entity.parent_entity_id
            while root_id is not None and root_id not in root_delta:
                root_id = entity_by_id[root_id].parent_entity_id
            delta = root_delta.get(root_id or "")
            if delta is None:
                updates[entity.entity_id] = entity
            else:
                root = entity_by_id[str(root_id)]
                yaw_delta = math.radians(delta[2])
                relative_x = entity.center_xy_m[0] - root.center_xy_m[0]
                relative_y = entity.center_xy_m[1] - root.center_xy_m[1]
                updates[entity.entity_id] = entity.model_copy(
                    update={
                        "center_xy_m": (
                            root.center_xy_m[0]
                            + delta[0]
                            + math.cos(yaw_delta) * relative_x
                            - math.sin(yaw_delta) * relative_y,
                            root.center_xy_m[1]
                            + delta[1]
                            + math.sin(yaw_delta) * relative_x
                            + math.cos(yaw_delta) * relative_y,
                        ),
                        "yaw_deg": entity.yaw_deg + delta[2],
                    }
                )
        result.append(
            (
                attempt,
                spec.model_copy(
                    update={"entities": [updates[entity.entity_id] for entity in spec.entities]}
                ),
            )
        )
    return result


def load_metric_layout_spec_from_contract(
    contract_path: Path, contract: Any
) -> MetricLayoutSpec | None:
    relative = getattr(contract, "metric_layout_spec_path", None)
    expected = getattr(contract, "metric_layout_spec_sha256", None)
    if not relative:
        return None
    path = (contract_path.resolve().parent / str(relative)).resolve()
    if not path.is_relative_to(contract_path.resolve().parent) or not path.is_file():
        raise FileNotFoundError("frozen metric layout spec is missing or escapes case_design")
    if expected and _sha256_file(path) != expected:
        raise ValueError("frozen metric layout spec hash mismatch")
    return MetricLayoutSpec.model_validate_json(path.read_text(encoding="utf-8"))
