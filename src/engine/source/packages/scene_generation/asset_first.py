from __future__ import annotations

import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageDraw
from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely import affinity  # type: ignore[import-untyped]
from shapely.geometry import LineString, Point, Polygon, box  # type: ignore[import-untyped]
from shapely.ops import unary_union  # type: ignore[import-untyped]

from packages.asset_registry.certification_models import FrontConfidenceGrade
from packages.asset_registry.descriptors import AssetDescriptor, Point2
from packages.asset_registry.front_certification import definition_for_category
from packages.asset_registry.front_policy import effective_functional_front_axis
from packages.asset_registry.release import load_active_descriptors
from packages.core.files import atomic_write_text
from packages.scene_generation.metric_layout import (
    MetricEntityLayout,
    MetricKeepOutRegion,
    MetricLayoutSpec,
    MetricZone,
    NaturalPerturbationPolicy,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


@lru_cache(maxsize=4096)
def _sha256_file_cached(path_text: str, size: int, modified_ns: int) -> str:
    del size, modified_ns
    digest = hashlib.sha256()
    with Path(path_text).open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_file(path: Path) -> str:
    resolved = path.resolve()
    stat = resolved.stat()
    return _sha256_file_cached(str(resolved), stat.st_size, stat.st_mtime_ns)


def file_hash_cache_stats() -> dict[str, int]:
    info = _sha256_file_cached.cache_info()
    return {
        "hits": info.hits,
        "misses": info.misses,
        "maxsize": int(info.maxsize or 0),
        "currsize": info.currsize,
    }


def clear_file_hash_cache() -> None:
    _sha256_file_cached.cache_clear()


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class FurnitureAssetChoice(_StrictModel):
    """The complete authority of the Furniture Agent in the v2 flow.

    Deliberately no XY, yaw, dimensions, scale, or footprint fields exist.  The
    strict model rejects attempts by an Agent to smuggle pose authority into the
    frozen selection artifact.
    """

    entity_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    asset_id: str = Field(min_length=1)
    zone_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    parent_entity_id: str | None = None
    semantic_role: str = Field(min_length=1)
    placement_preference: Literal[
        "zone_center",
        "north_wall",
        "south_wall",
        "east_wall",
        "west_wall",
        "zone_east",
        "zone_west",
        "near_anchor",
    ] = "zone_center"
    near_entity_id: str | None = None
    face_entity_id: str | None = None
    near_distance_m: tuple[float, float] | None = None
    relative_to_anchor: Literal[
        "north",
        "south",
        "east",
        "west",
        "north_east",
        "north_west",
        "south_east",
        "south_west",
    ] | None = None
    functional_front_semantics: Literal[
        "seating_gaze", "bed_foot", "operation_side", "screen_normal"
    ] | None = None
    functional_front_axis: Literal["+X", "-X", "+Y", "-Y"] | None = None
    functional_front_source: Literal[
        "geometry_backrest_verified",
        "geometry_headboard_verified",
        "multiview_geometry_consensus",
        "multiview_affordance_consensus",
    ] | None = None
    functional_front_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    functional_front_evidence: list[str] = Field(default_factory=list)
    minimum_front_confidence_grade: FrontConfidenceGrade = FrontConfidenceGrade.HIGH

    @model_validator(mode="after")
    def validate_relation(self) -> FurnitureAssetChoice:
        if self.placement_preference == "near_anchor" and not self.near_entity_id:
            raise ValueError("near_anchor requires near_entity_id")
        if (self.near_distance_m or self.relative_to_anchor) and not self.near_entity_id:
            raise ValueError("distance/relative constraints require near_entity_id")
        if self.near_distance_m and (
            self.near_distance_m[0] < 0
            or self.near_distance_m[1] <= 0
            or self.near_distance_m[1] < self.near_distance_m[0]
        ):
            raise ValueError("near_distance_m must be an increasing non-negative range")
        functional_values = (
            self.functional_front_semantics,
            self.functional_front_axis,
            self.functional_front_source,
            self.functional_front_confidence,
        )
        if any(value is not None for value in functional_values):
            if not all(value is not None for value in functional_values):
                raise ValueError("functional-front certificate fields must be complete")
            if (self.functional_front_confidence or 0.0) < 0.85:
                raise ValueError("functional-front confidence must be at least 0.85")
            if not self.functional_front_evidence:
                raise ValueError("functional-front certificate requires evidence")
        if self.entity_id in {
            self.near_entity_id,
            self.parent_entity_id,
            self.face_entity_id,
        }:
            raise ValueError("entity cannot depend on itself")
        return self


class AssetSelectionSpec(_StrictModel):
    schema_version: Literal["2.0"] = "2.0"
    generated_by: Literal["Furniture Agent"] = "Furniture Agent"
    pose_authority: Literal["none"] = "none"
    descriptor_index: str
    descriptor_index_sha256: str
    choices: list[FurnitureAssetChoice] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_choices(self) -> AssetSelectionSpec:
        entity_ids = [choice.entity_id for choice in self.choices]
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError("Furniture Agent emitted duplicate entity IDs")
        known = set(entity_ids)
        for choice in self.choices:
            for reference in (
                choice.parent_entity_id,
                choice.near_entity_id,
                choice.face_entity_id,
            ):
                if reference and reference not in known:
                    raise ValueError(f"{choice.entity_id} references unknown entity {reference}")
        return self


class AssetFirstZone(_StrictModel):
    zone_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    polygon_xy_m: list[Point2] = Field(min_length=3)


class AssetFirstOpening(_StrictModel):
    opening_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    kind: Literal["door", "window"]
    wall: Literal["north", "south", "east", "west"]
    center_m: float
    width_m: float = Field(gt=0)
    height_m: float = Field(gt=0)
    sill_height_m: float = Field(default=0.0, ge=0)
    door_hinge: Literal["left", "right"] = "left"
    door_open_angle_deg: float = Field(default=32.0, ge=15.0, le=90.0)
    keep_out_polygon_xy_m: list[Point2] = Field(min_length=3)
    planning_only: bool = False


class AssetFirstRoomRequest(_StrictModel):
    robot_id: str | None = None
    robot_constraints_enabled: bool = True
    task_object_entity_id: str | None = None
    room_dimensions_m: tuple[float, float, float]
    zones: list[AssetFirstZone] = Field(min_length=1)
    openings: list[AssetFirstOpening] = Field(default_factory=list)
    route_centerline_xy_m: list[Point2] = Field(min_length=2)
    route_width_m: float = Field(default=1.2, ge=1.2)
    robot_start_xy_m: Point2
    solver_grid_m: float = Field(default=0.1, gt=0, le=0.5)

    @model_validator(mode="after")
    def validate_room(self) -> AssetFirstRoomRequest:
        if any(not math.isfinite(value) or value <= 0 for value in self.room_dimensions_m):
            raise ValueError("room dimensions must be finite and positive")
        room = box(
            -self.room_dimensions_m[0] / 2,
            -self.room_dimensions_m[1] / 2,
            self.room_dimensions_m[0] / 2,
            self.room_dimensions_m[1] / 2,
        )
        for zone in self.zones:
            polygon = Polygon(zone.polygon_xy_m)
            if not polygon.is_valid or not room.buffer(1.0e-6).covers(polygon):
                raise ValueError(f"zone {zone.zone_id} is invalid or outside the room")
        route = LineString(self.route_centerline_xy_m).buffer(
            self.route_width_m / 2.0, cap_style="flat", join_style="round"
        )
        if route.is_empty or not room.buffer(1.0e-6).covers(route):
            raise ValueError("robot route is empty or outside the room")
        if not route.buffer(1.0e-6).covers(Point(self.robot_start_xy_m)):
            raise ValueError("robot start is not on the route")
        return self


class AssetFirstHardCheck(_StrictModel):
    check_id: str
    passed: bool
    details: str
    entity_ids: list[str] = Field(default_factory=list)


class AssetFirstValidationReport(_StrictModel):
    schema_version: Literal["2.0"] = "2.0"
    passed: bool
    checks: list[AssetFirstHardCheck]
    failures: list[str] = Field(default_factory=list)


def freeze_asset_selection(
    descriptor_index: Path,
    choices: list[FurnitureAssetChoice],
    output_path: Path,
) -> AssetSelectionSpec:
    descriptor_index = descriptor_index.resolve()
    if not descriptor_index.is_file():
        raise FileNotFoundError(descriptor_index)
    spec = AssetSelectionSpec(
        descriptor_index=str(descriptor_index),
        descriptor_index_sha256=_sha256_file(descriptor_index),
        choices=choices,
    )
    atomic_write_text(output_path, spec.model_dump_json(indent=2) + "\n")
    return spec


def _centered_polygon(points: list[Point2], center: Point2, scale: float) -> Polygon:
    polygon = Polygon(points)
    visual_center = polygon.centroid
    polygon = affinity.translate(polygon, xoff=-visual_center.x, yoff=-visual_center.y)
    polygon = affinity.scale(polygon, xfact=scale, yfact=scale, origin=(0.0, 0.0))
    return affinity.translate(polygon, xoff=center[0], yoff=center[1])


def _local_polygons(descriptor: AssetDescriptor, scale: float) -> dict[str, Polygon]:
    visual = Polygon(descriptor.visual_footprint_polygon_m)
    center = visual.centroid

    def normalized(points: list[Point2]) -> Polygon:
        polygon = Polygon(points)
        polygon = affinity.translate(polygon, xoff=-center.x, yoff=-center.y)
        return affinity.scale(polygon, xfact=scale, yfact=scale, origin=(0.0, 0.0))

    clearances = [normalized(item.polygon_m) for item in descriptor.operational_clearance]
    operational = unary_union(clearances).convex_hull if clearances else Polygon()
    return {
        "visual": normalized(descriptor.visual_footprint_polygon_m),
        "collision": normalized(descriptor.collision_footprint_polygon_m),
        "support": normalized(descriptor.support_footprint_polygon_m),
        "reserve": normalized(descriptor.layout_reserve_envelope_polygon_m),
        "operational": operational,
    }


def _world(local: Polygon, center: Point2, yaw_deg: float) -> Polygon:
    rotated = affinity.rotate(local, yaw_deg, origin=(0.0, 0.0))
    return affinity.translate(rotated, xoff=center[0], yoff=center[1])


def _polygon_points(polygon: Polygon) -> list[Point2]:
    if polygon.is_empty:
        return []
    return [(round(float(x), 6), round(float(y), 6)) for x, y in polygon.exterior.coords[:-1]]


_FRONT_AXIS_VECTORS: dict[str, Point2] = {
    "+X": (1.0, 0.0),
    "-X": (-1.0, 0.0),
    "+Y": (0.0, 1.0),
    "-Y": (0.0, -1.0),
}


def _is_direction_sensitive(descriptor: AssetDescriptor) -> bool:
    return definition_for_category(descriptor.category).functional_semantics in {
        "seating_gaze",
        "bed_foot",
        "operation_side",
        "screen_normal",
    }


def _certified_placement_front_axis(
    choice: FurnitureAssetChoice,
    descriptor: AssetDescriptor,
) -> str | None:
    """Return a functional front only when a placement certificate exists.

    ``descriptor.front_axis`` is retained for compatibility and geometry
    rotation, but it is not evidence that an object has a usable front.  In
    particular, it must never cause a chair, cabinet, display, or bed to be
    described as correctly facing an entity or a room opening.
    """

    descriptor_axis = effective_functional_front_axis(
        descriptor,
        minimum=choice.minimum_front_confidence_grade,
    )
    if descriptor_axis is not None:
        return descriptor_axis
    if (
        choice.functional_front_axis is not None
        and choice.functional_front_source is not None
        and (choice.functional_front_confidence or 0.0) >= 0.85
        and bool(choice.functional_front_evidence)
    ):
        return choice.functional_front_axis
    return None


def _normalize_yaw(value: float) -> float:
    return float(((value + 180.0) % 360.0) - 180.0)


def _world_front_vector(front_axis: str, yaw_deg: float) -> Point2:
    local_x, local_y = _FRONT_AXIS_VECTORS[front_axis]
    yaw = math.radians(yaw_deg)
    return (
        math.cos(yaw) * local_x - math.sin(yaw) * local_y,
        math.sin(yaw) * local_x + math.cos(yaw) * local_y,
    )


def _yaw_toward_vector(front_axis: str, target: Point2) -> float:
    if math.hypot(*target) <= 1.0e-9:
        raise ValueError("facing target cannot coincide with the entity center")
    desired_angle = math.degrees(math.atan2(target[1], target[0]))
    local_x, local_y = _FRONT_AXIS_VECTORS[front_axis]
    local_angle = math.degrees(math.atan2(local_y, local_x))
    return _normalize_yaw(desired_angle - local_angle)


def _candidate_yaws(
    choice: FurnitureAssetChoice,
    descriptor: AssetDescriptor,
    center: Point2,
    placed_centers: dict[str, Point2],
) -> list[float]:
    certified_front = _certified_placement_front_axis(choice, descriptor)
    if choice.face_entity_id:
        if certified_front is None:
            raise ValueError(
                "facing placement requires a verified semantic front: "
                f"entity={choice.entity_id} asset={descriptor.asset_id}"
            )
        target = placed_centers.get(choice.face_entity_id)
        if target is None:
            raise ValueError(
                f"facing target is not placed for {choice.entity_id}: {choice.face_entity_id}"
            )
        direction = (target[0] - center[0], target[1] - center[1])
        if math.hypot(*direction) <= 1.0e-9:
            return []
        return [
            _yaw_toward_vector(
                certified_front,
                direction,
            )
        ]
    preference = choice.placement_preference
    if preference in {"zone_west", "zone_east"}:
        return [0.0, 180.0]
    inward = {
        "north_wall": (0.0, -1.0),
        "south_wall": (0.0, 1.0),
        "east_wall": (-1.0, 0.0),
        "west_wall": (1.0, 0.0),
    }.get(preference)
    if inward is not None:
        # Direction-sensitive categories have already been rejected above
        # without a certificate.  Direction-neutral assets may use their
        # authored geometry axis for a purely geometric wall alignment.
        return [_yaw_toward_vector(certified_front or descriptor.front_axis, inward)]
    if descriptor.wall_affinity == "required":
        return [0.0, 90.0, 180.0, -90.0]
    return [0.0, 180.0, 90.0, -90.0]


def _candidate_score(
    center: Point2,
    choice: FurnitureAssetChoice,
    zone: Polygon,
    room: Polygon,
    placed_centers: dict[str, Point2],
) -> tuple[float, float, float]:
    point = Point(center)
    zone_center = zone.centroid
    wall_distance = {
        "north_wall": abs(room.bounds[3] - center[1]),
        "south_wall": abs(center[1] - room.bounds[1]),
        "east_wall": abs(room.bounds[2] - center[0]),
        "west_wall": abs(center[0] - room.bounds[0]),
        "zone_east": abs(zone.bounds[2] - center[0]),
        "zone_west": abs(center[0] - zone.bounds[0]),
    }.get(choice.placement_preference, point.distance(zone_center))
    anchor_distance = 0.0
    relation_slot_cost = 0.0
    if choice.near_entity_id and choice.near_entity_id in placed_centers:
        anchor = placed_centers[choice.near_entity_id]
        anchor_distance = math.dist(center, anchor)
        if choice.relative_to_anchor:
            direction = {
                "north": (0.0, 1.0),
                "south": (0.0, -1.0),
                "east": (1.0, 0.0),
                "west": (-1.0, 0.0),
                # Table-side diagonal slots are primarily north/south with a
                # smaller lateral component.  A 45-degree target pushed paired
                # chairs toward room corners instead of beside one another.
                "north_east": (0.42, math.sqrt(1.0 - 0.42**2)),
                "north_west": (-0.42, math.sqrt(1.0 - 0.42**2)),
                "south_east": (0.42, -math.sqrt(1.0 - 0.42**2)),
                "south_west": (-0.42, -math.sqrt(1.0 - 0.42**2)),
            }[choice.relative_to_anchor]
            preferred_distance = (
                sum(choice.near_distance_m) / 2.0
                if choice.near_distance_m
                else max(anchor_distance, 0.9)
            )
            semantic_slot = (
                anchor[0] + direction[0] * preferred_distance,
                anchor[1] + direction[1] * preferred_distance,
            )
            relation_slot_cost = math.dist(center, semantic_slot)
    stable = int(hashlib.sha256(f"{choice.entity_id}:{center}".encode()).hexdigest()[:8], 16)
    if choice.near_distance_m:
        preferred_distance = sum(choice.near_distance_m) / 2.0
        anchor_distance_cost = abs(anchor_distance - preferred_distance)
    else:
        anchor_distance_cost = anchor_distance
    return (
        wall_distance + anchor_distance_cost * 1.5 + relation_slot_cost * 3.0,
        point.distance(zone_center),
        stable / 2**32,
    )


def _relation_satisfied(
    center: Point2,
    choice: FurnitureAssetChoice,
    placed_centers: dict[str, Point2],
) -> bool:
    if not choice.near_entity_id:
        return True
    anchor = placed_centers.get(choice.near_entity_id)
    if anchor is None:
        return False
    delta_x = center[0] - anchor[0]
    delta_y = center[1] - anchor[1]
    distance = math.hypot(delta_x, delta_y)
    if choice.near_distance_m and not (
        choice.near_distance_m[0] - 1.0e-9
        <= distance
        <= choice.near_distance_m[1] + 1.0e-9
    ):
        return False
    relative = choice.relative_to_anchor
    if relative is None or distance <= 1.0e-9:
        return relative is None
    tolerance = math.cos(math.radians(42.5 if "_" in relative else 45.0))
    target = {
        "north": (0.0, 1.0),
        "south": (0.0, -1.0),
        "east": (1.0, 0.0),
        "west": (-1.0, 0.0),
        "north_east": (0.42, math.sqrt(1.0 - 0.42**2)),
        "north_west": (-0.42, math.sqrt(1.0 - 0.42**2)),
        "south_east": (0.42, -math.sqrt(1.0 - 0.42**2)),
        "south_west": (-0.42, -math.sqrt(1.0 - 0.42**2)),
    }[relative]
    alignment = (delta_x * target[0] + delta_y * target[1]) / distance
    return alignment >= tolerance


def _grid_candidates(zone: Polygon, step: float) -> list[Point2]:
    min_x, min_y, max_x, max_y = zone.bounds
    output: list[Point2] = []
    x = math.ceil(min_x / step) * step
    while x <= max_x + 1.0e-8:
        y = math.ceil(min_y / step) * step
        while y <= max_y + 1.0e-8:
            if zone.buffer(1.0e-8).covers(Point(x, y)):
                output.append((round(x, 6), round(y, 6)))
            y += step
        x += step
    return output


def _choices_share_functional_group(
    left: FurnitureAssetChoice,
    right: FurnitureAssetChoice,
) -> bool:
    """Return true for explicitly related furniture whose use envelopes may overlap.

    A pulled-out desk chair and its desk, or two chairs at the same table, need
    overlapping *operational* space to be usable.  Their physical collision
    footprints must remain disjoint; unrelated furniture still reserves its full
    safety/operation envelope.
    """

    if left.entity_id in {right.near_entity_id, right.face_entity_id}:
        return True
    if right.entity_id in {left.near_entity_id, left.face_entity_id}:
        return True
    return bool(
        left.near_entity_id
        and left.near_entity_id == right.near_entity_id
        and left.relative_to_anchor
        and right.relative_to_anchor
    )


def _make_entity(
    choice: FurnitureAssetChoice,
    descriptor: AssetDescriptor,
    zone: MetricZone,
    local: dict[str, Polygon],
    center: Point2,
    yaw: float,
    descriptor_ref: str,
) -> MetricEntityLayout:
    worlds = {name: _world(polygon, center, yaw) for name, polygon in local.items()}
    rectangle = worlds["visual"].minimum_rotated_rectangle
    coordinates = list(rectangle.exterior.coords)[:-1]
    lengths = [math.dist(coordinates[index], coordinates[(index + 1) % 4]) for index in range(4)]
    longest = max(range(4), key=lengths.__getitem__)
    first, second = coordinates[longest], coordinates[(longest + 1) % 4]
    obb_yaw = math.degrees(math.atan2(second[1] - first[1], second[0] - first[0]))
    reserve_bounds = worlds["reserve"].bounds
    footprint_m = (
        float(reserve_bounds[2] - reserve_bounds[0]),
        float(reserve_bounds[3] - reserve_bounds[1]),
    )
    mount = {
        "floor": "FLOOR",
        "wall": "WALL",
        "ceiling": "CEILING",
        "surface": "SURFACE",
    }[descriptor.support_type]
    certified_front = _certified_placement_front_axis(choice, descriptor)
    world_front = (
        _world_front_vector(certified_front, yaw) if certified_front is not None else None
    )
    return MetricEntityLayout(
        entity_id=choice.entity_id,
        center_xy_m=center,
        yaw_deg=yaw,
        footprint_m=footprint_m,
        zone_id=zone.zone_id,
        zone_polygon_xy_m=zone.polygon_xy_m,
        parent_entity_id=choice.parent_entity_id,
        mount=mount,
        allow_natural_perturbation=False,
        asset_id=descriptor.asset_id,
        asset_sha256=descriptor.sha256,
        asset_descriptor_ref=descriptor_ref,
        asset_locked=True,
        canonical_uniform_scale=1.0,
        dimensions_m=descriptor.native_bbox_m,
        category=descriptor.category,
        display_name=descriptor.display_name,
        support_type=descriptor.support_type,
        quality_overall=descriptor.quality.overall,
        asset_status="ACTIVE",
        visual_footprint_local_m=_polygon_points(local["visual"]),
        collision_footprint_local_m=_polygon_points(local["collision"]),
        support_footprint_local_m=_polygon_points(local["support"]),
        visual_footprint_xy_m=_polygon_points(worlds["visual"]),
        collision_footprint_xy_m=_polygon_points(worlds["collision"]),
        support_footprint_xy_m=_polygon_points(worlds["support"]),
        layout_reserve_envelope_xy_m=_polygon_points(worlds["reserve"]),
        operational_clearance_polygon_xy_m=_polygon_points(worlds["operational"]),
        canonical_front_axis=certified_front,
        world_front_vector_xy=(
            round(world_front[0], 9),
            round(world_front[1], 9),
        ) if world_front is not None else None,
        facing_target_entity_id=choice.face_entity_id,
        near_entity_id=choice.near_entity_id,
        near_distance_m=choice.near_distance_m,
        relative_to_anchor=choice.relative_to_anchor,
        functional_front_semantics=choice.functional_front_semantics,
        functional_front_source=choice.functional_front_source,
        functional_front_confidence=choice.functional_front_confidence,
        functional_front_evidence=choice.functional_front_evidence,
        rotated_obb_m={
            "center_m": [
                round(float(rectangle.centroid.x), 6),
                round(float(rectangle.centroid.y), 6),
                round(descriptor.height_m / 2.0, 6),
            ],
            "size_m": [
                round(float(lengths[longest]), 6),
                round(float(lengths[(longest + 1) % 4]), 6),
                round(descriptor.height_m, 6),
            ],
            "yaw_deg": round(float(((obb_yaw + 180.0) % 360.0) - 180.0), 6),
            "footprint_polygon_xy_m": _polygon_points(rectangle),
        },
    )


def compile_asset_first_layout(
    selection_path: Path,
    room_request: AssetFirstRoomRequest,
    *,
    descriptor_refs: dict[str, str] | None = None,
) -> MetricLayoutSpec:
    selection_path = selection_path.resolve()
    selection = AssetSelectionSpec.model_validate_json(selection_path.read_text(encoding="utf-8"))
    index_path = Path(selection.descriptor_index).resolve()
    if _sha256_file(index_path) != selection.descriptor_index_sha256:
        raise ValueError("asset descriptor index changed after Furniture Agent selection")
    descriptors = load_active_descriptors(
        index_path, [choice.asset_id for choice in selection.choices]
    )
    descriptor_by_id = {descriptor.asset_id: descriptor for descriptor in descriptors}
    missing = {choice.asset_id for choice in selection.choices} - set(descriptor_by_id)
    if missing:
        raise ValueError(f"Furniture Agent selected unavailable assets: {sorted(missing)}")
    for choice in selection.choices:
        descriptor = descriptor_by_id[choice.asset_id]
        category_semantics = definition_for_category(descriptor.category).functional_semantics
        direction_sensitive = _is_direction_sensitive(descriptor)
        if (
            not choice.face_entity_id
            and not choice.functional_front_semantics
            and not direction_sensitive
        ):
            continue
        confidence = descriptor.front_confidence or descriptor.confidence.get(
            "front_axis", 0.0
        )
        descriptor_axis = effective_functional_front_axis(
            descriptor,
            minimum=choice.minimum_front_confidence_grade,
        )
        descriptor_certified = descriptor_axis is not None
        functional_certified = (
            choice.functional_front_axis is not None
            and choice.functional_front_source is not None
            and (choice.functional_front_confidence or 0.0) >= 0.85
            and bool(choice.functional_front_evidence)
        )
        if not descriptor_certified and not functional_certified:
            raise ValueError(
                "direction-sensitive asset requires a verified semantic front: "
                f"entity={choice.entity_id} asset={descriptor.asset_id} "
                f"category_semantics={category_semantics} "
                f"method={descriptor.front_method.value} "
                f"grade={descriptor.front_confidence_grade.value} confidence={confidence:.3f}"
            )
        if choice.functional_front_source in {
            "multiview_geometry_consensus",
            "multiview_affordance_consensus",
        } and (
            not descriptor_certified or choice.functional_front_axis != descriptor_axis
        ):
            raise ValueError(
                "functional-front consensus does not match the descriptor certificate: "
                f"entity={choice.entity_id}"
            )
    for descriptor in descriptors:
        source = Path(descriptor.canonical_path)
        if not source.is_file() or _sha256_file(source) != descriptor.sha256:
            raise ValueError(f"asset changed after certification: {descriptor.asset_id}")
    width, depth, height = room_request.room_dimensions_m
    room = box(-width / 2.0, -depth / 2.0, width / 2.0, depth / 2.0)
    zones = [
        MetricZone(zone_id=zone.zone_id, polygon_xy_m=zone.polygon_xy_m)
        for zone in room_request.zones
    ]
    zone_by_id = {zone.zone_id: zone for zone in zones}
    unknown_zones = {choice.zone_id for choice in selection.choices} - set(zone_by_id)
    if unknown_zones:
        raise ValueError(f"Furniture Agent selected unknown zones: {sorted(unknown_zones)}")
    route = LineString(room_request.route_centerline_xy_m).buffer(
        room_request.route_width_m / 2.0, cap_style="flat", join_style="round"
    )
    if not isinstance(route, Polygon):
        raise ValueError("asset-first route is not one polygon")
    keep_outs = [
        MetricKeepOutRegion(
            region_id=opening.opening_id,
            kind=opening.kind,
            polygon_xy_m=opening.keep_out_polygon_xy_m,
        )
        for opening in room_request.openings
    ]
    fixed_obstacles = [route, *[Polygon(region.polygon_xy_m) for region in keep_outs]]
    choice_by_id = {choice.entity_id: choice for choice in selection.choices}
    unresolved = set(choice_by_id)
    placed: dict[str, MetricEntityLayout] = {}
    placed_reserves: dict[str, Polygon] = {}
    placed_centers: dict[str, Point2] = {}
    while unresolved:
        ready = [
            choice_by_id[entity_id]
            for entity_id in unresolved
            if (
                not choice_by_id[entity_id].parent_entity_id
                or choice_by_id[entity_id].parent_entity_id in placed
            )
            and (
                not choice_by_id[entity_id].near_entity_id
                or choice_by_id[entity_id].near_entity_id in placed
            )
            and (
                not choice_by_id[entity_id].face_entity_id
                or choice_by_id[entity_id].face_entity_id in placed
            )
        ]
        if not ready:
            raise ValueError(
                f"cyclic or unresolved asset placement dependencies: {sorted(unresolved)}"
            )
        ready.sort(
            key=lambda choice: (
                choice.parent_entity_id is not None,
                -Polygon(descriptor_by_id[choice.asset_id].layout_reserve_envelope_polygon_m).area,
                choice.entity_id,
            )
        )
        for choice in ready:
            descriptor = descriptor_by_id[choice.asset_id]
            local = _local_polygons(descriptor, 1.0)
            zone_record = zone_by_id[choice.zone_id]
            zone = Polygon(zone_record.polygon_xy_m)
            selected_pose: tuple[Point2, float] | None = None
            if choice.parent_entity_id:
                parent = placed[choice.parent_entity_id]
                parent_surface = Polygon(parent.visual_footprint_xy_m).buffer(-0.03)
                if parent_surface.is_empty:
                    parent_surface = Polygon(parent.visual_footprint_xy_m)
                candidate_centers = [
                    (float(parent_surface.centroid.x), float(parent_surface.centroid.y)),
                    *_grid_candidates(parent_surface, max(0.05, room_request.solver_grid_m / 2.0)),
                ]
                if (room_request.robot_constraints_enabled
                        and choice.entity_id == room_request.task_object_entity_id):
                    from packages.robots.task_constraints import depth_limits, get_task_constraints
                    from packages.scene_generation.robot_constraints import service_frame
                    profile = get_task_constraints(room_request.robot_id)
                    parent_descriptor = descriptor_by_id[parent.asset_id]
                    support_height = parent.base_elevation_m + parent_descriptor.height_m
                    low, high = profile["support_height_range_m"]
                    if not low <= support_height <= high:
                        raise ValueError(f"robot_constraints:support_height:{support_height}:{parent.entity_id}")
                    if min(descriptor.native_bbox_m) > profile["max_grip_dimension_m"]:
                        raise ValueError(f"robot_constraints:grip_dimension:{choice.entity_id}")
                    edge, normal, _ = service_frame(parent, parent_descriptor, room)
                    comfort, reachable = depth_limits(profile, support_height)
                    def placement_depth(center):
                        return (edge.x-center[0])*normal[0]+(edge.y-center[1])*normal[1]
                    candidate_centers = [center for center in candidate_centers[1:]
                                         if 0 <= placement_depth(center) <= reachable]
                    candidate_centers.sort(key=lambda center: (placement_depth(center) > comfort, placement_depth(center)))
                for center in candidate_centers:
                    for yaw in _candidate_yaws(choice, descriptor, center, placed_centers):
                        visual = _world(local["visual"], center, yaw)
                        if parent_surface.buffer(1.0e-6).covers(visual):
                            selected_pose = (center, yaw)
                            break
                    if selected_pose:
                        break
            else:
                candidates = _grid_candidates(zone, room_request.solver_grid_m)
                candidates.sort(
                    key=lambda center: _candidate_score(center, choice, zone, room, placed_centers)
                )
                for center in candidates:
                    if not _relation_satisfied(center, choice, placed_centers):
                        continue
                    for yaw in _candidate_yaws(choice, descriptor, center, placed_centers):
                        reserve = _world(local["reserve"], center, yaw)
                        collision = _world(local["collision"], center, yaw)
                        if not room.buffer(1.0e-6).covers(reserve):
                            continue
                        if not zone.buffer(1.0e-6).covers(reserve):
                            continue
                        if any(reserve.intersects(obstacle) for obstacle in fixed_obstacles):
                            continue
                        placement_conflict = False
                        for other_id, other_reserve in placed_reserves.items():
                            other_choice = choice_by_id[other_id]
                            if _choices_share_functional_group(choice, other_choice):
                                other_collision = Polygon(
                                    placed[other_id].collision_footprint_xy_m
                                )
                                if (
                                    collision.intersection(other_collision).area
                                    > 1.0e-7
                                ):
                                    placement_conflict = True
                                    break
                            elif reserve.intersection(other_reserve).area > 1.0e-7:
                                placement_conflict = True
                                break
                        if placement_conflict:
                            continue
                        selected_pose = (center, yaw)
                        break
                    if selected_pose:
                        break
            if selected_pose is None:
                occupied = {
                    entity_id: {
                        "center_xy_m": placed[entity_id].center_xy_m,
                        "reserve_bounds_xy_m": [round(value, 3) for value in polygon.bounds],
                    }
                    for entity_id, polygon in sorted(placed_reserves.items())
                }
                raise ValueError(
                    "deterministic asset-first solver found no feasible pose for "
                    f"{choice.entity_id} "
                    f"({descriptor.asset_id}) in zone {choice.zone_id}; "
                    f"already_placed={json.dumps(occupied, sort_keys=True)}"
                )
            center, yaw = selected_pose
            descriptor_ref = (
                descriptor_refs[choice.entity_id]
                if descriptor_refs and choice.entity_id in descriptor_refs
                else f"{index_path}#asset_id={descriptor.asset_id}"
            )
            entity = _make_entity(
                choice, descriptor, zone_record, local, center, yaw, descriptor_ref
            )
            placed[choice.entity_id] = entity
            placed_centers[choice.entity_id] = center
            if not choice.parent_entity_id:
                placed_reserves[choice.entity_id] = Polygon(entity.layout_reserve_envelope_xy_m)
            unresolved.remove(choice.entity_id)
    ordered_entities = [placed[choice.entity_id] for choice in selection.choices]
    spec = MetricLayoutSpec(
        schema_version="2.0",
        source_blueprint="rich_blueprint.png",
        source_blueprint_sha256="0" * 64,
        source_hints_sha256=_canonical_sha256(selection.model_dump(mode="json")),
        room_dimensions_m=(width, depth, height),
        room_polygon_mode="dimensions_box",
        room_polygon_xy_m=[
            (-width / 2, -depth / 2),
            (width / 2, -depth / 2),
            (width / 2, depth / 2),
            (-width / 2, depth / 2),
        ],
        zones=zones,
        entities=ordered_entities,
        keep_out_regions=keep_outs,
        route_width_m=room_request.route_width_m,
        route_polygon_xy_m=_polygon_points(route),
        robot_start_xy_m=room_request.robot_start_xy_m,
        footprint_tolerance_m=0.02,
        footprint_validation_mode="target",
        natural_perturbation=NaturalPerturbationPolicy(enabled=False),
        asset_descriptor_index=str(index_path),
        asset_selection_path=str(selection_path),
        asset_selection_sha256=_sha256_file(selection_path),
        layout_truth_sha256=None,
        room_shell_source="metric_layout_spec",
        furniture_agent_pose_authority="none",
        coordinate_solver="deterministic_asset_certificate_grid_v3_front_aware",
        asset_reselection_count=0,
    )
    validation = validate_asset_first_layout(
        spec, selection=selection, descriptors=descriptor_by_id
    )
    if not validation.passed:
        failed_details = {
            item.check_id: item.details for item in validation.checks if not item.passed
        }
        raise ValueError(
            "asset-first hard checks failed: " + json.dumps(failed_details, sort_keys=True)
        )
    payload = spec.model_dump(mode="json")
    payload["layout_truth_sha256"] = _canonical_sha256({**payload, "layout_truth_sha256": None})
    return MetricLayoutSpec.model_validate(payload)


def validate_asset_first_layout(
    spec: MetricLayoutSpec,
    *,
    selection: AssetSelectionSpec | None = None,
    descriptors: dict[str, AssetDescriptor] | None = None,
) -> AssetFirstValidationReport:
    checks: list[AssetFirstHardCheck] = []

    def check(
        check_id: str, passed: bool, details: str, entity_ids: list[str] | None = None
    ) -> None:
        checks.append(
            AssetFirstHardCheck(
                check_id=check_id,
                passed=passed,
                details=details,
                entity_ids=entity_ids or [],
            )
        )

    check("schema_v2", spec.schema_version == "2.0", f"schema={spec.schema_version}")
    check(
        "furniture_agent_has_no_pose_authority",
        spec.furniture_agent_pose_authority == "none"
        and (selection is None or selection.pose_authority == "none"),
        f"layout={spec.furniture_agent_pose_authority}; "
        f"selection={getattr(selection, 'pose_authority', None)}",
    )
    room = Polygon(spec.room_polygon_xy_m)
    route = Polygon(spec.route_polygon_xy_m)
    zones = {zone.zone_id: Polygon(zone.polygon_xy_m) for zone in spec.zones}
    entity_by_id = spec.entity_by_id
    front_aware = bool(spec.coordinate_solver and "front_aware" in spec.coordinate_solver)
    for entity in spec.entities:
        visual = Polygon(entity.visual_footprint_xy_m)
        collision = Polygon(entity.collision_footprint_xy_m)
        support = Polygon(entity.support_footprint_xy_m)
        operational = (
            Polygon(entity.operational_clearance_polygon_xy_m)
            if entity.operational_clearance_polygon_xy_m
            else Polygon()
        )
        reserve = Polygon(entity.layout_reserve_envelope_xy_m)
        for label, polygon in (
            ("visual", visual),
            ("collision", collision),
            ("support", support),
            ("reserve", reserve),
        ):
            check(
                f"{entity.entity_id}_{label}_inside_room",
                room.buffer(1.0e-6).covers(polygon),
                f"{label} area={polygon.area:.6f}",
                [entity.entity_id],
            )
        check(
            f"{entity.entity_id}_inside_zone",
            zones[entity.zone_id].buffer(1.0e-6).covers(reserve),
            f"zone={entity.zone_id}",
            [entity.entity_id],
        )
        intersections = {
            label: route.intersection(polygon).area
            for label, polygon in (
                ("visual", visual),
                ("collision", collision),
                ("operational", operational),
            )
            if not polygon.is_empty
        }
        check(
            f"{entity.entity_id}_route_1p2m_clear",
            all(area <= 1.0e-8 for area in intersections.values()),
            json.dumps(intersections, sort_keys=True),
            [entity.entity_id],
        )
        local_visual = Polygon(entity.visual_footprint_local_m)
        rebuilt = _world(local_visual, entity.center_xy_m, entity.yaw_deg)
        check(
            f"{entity.entity_id}_pose_projection_consistent",
            rebuilt.hausdorff_distance(visual) <= 0.002,
            f"hausdorff_m={rebuilt.hausdorff_distance(visual):.6f}",
            [entity.entity_id],
        )
        obb = Polygon(entity.rotated_obb_m["footprint_polygon_xy_m"])
        expected_obb = visual.minimum_rotated_rectangle
        obb_coordinates = list(obb.exterior.coords)[:-1]
        expected_coordinates = list(expected_obb.exterior.coords)[:-1]
        obb_sizes = sorted(
            math.dist(obb_coordinates[index], obb_coordinates[(index + 1) % 4])
            for index in range(2)
        )
        expected_sizes = sorted(
            math.dist(expected_coordinates[index], expected_coordinates[(index + 1) % 4])
            for index in range(2)
        )
        obb_polygon_error = obb.hausdorff_distance(expected_obb)
        obb_center_error = obb.centroid.distance(expected_obb.centroid)
        obb_size_errors = [abs(obb_sizes[index] - expected_sizes[index]) for index in range(2)]
        check(
            f"{entity.entity_id}_rotated_obb_consistent",
            obb_polygon_error <= 0.002
            or (
                obb_center_error <= max(0.002, spec.footprint_tolerance_m)
                and all(error <= 0.002 for error in obb_size_errors)
            ),
            (
                f"hausdorff_m={obb_polygon_error:.6f}; "
                f"center_error_m={obb_center_error:.6f}; "
                f"sorted_size_errors_m={obb_size_errors}"
            ),
            [entity.entity_id],
        )
        descriptor = descriptors.get(entity.asset_id or "") if descriptors else None
        # A front certificate is mandatory only for an object whose category
        # has a functional side, an object explicitly facing another entity,
        # or an Agent-supplied functional certificate.  Neutral assets retain
        # a valid geometric yaw without pretending that it is semantic front.
        front_required = bool(
            entity.facing_target_entity_id
            or entity.functional_front_source
            or (descriptor is not None and _is_direction_sensitive(descriptor))
        )
        if front_aware and front_required:
            front_fields_present = (
                entity.canonical_front_axis in _FRONT_AXIS_VECTORS
                and entity.world_front_vector_xy is not None
            )
            check(
                f"{entity.entity_id}_certified_front_present",
                front_fields_present,
                (
                    f"axis={entity.canonical_front_axis}; "
                    f"world_vector={entity.world_front_vector_xy}"
                ),
                [entity.entity_id],
            )
            if front_fields_present:
                expected_front = _world_front_vector(
                    entity.canonical_front_axis or "+Y", entity.yaw_deg
                )
                front_error = math.dist(expected_front, entity.world_front_vector_xy or (0.0, 0.0))
                check(
                    f"{entity.entity_id}_front_vector_matches_yaw",
                    front_error <= 1.0e-6,
                    f"vector_error={front_error:.9f}",
                    [entity.entity_id],
                )
            if entity.facing_target_entity_id:
                target = entity_by_id[entity.facing_target_entity_id]
                vector = entity.world_front_vector_xy or (0.0, 0.0)
                delta = (
                    target.center_xy_m[0] - entity.center_xy_m[0],
                    target.center_xy_m[1] - entity.center_xy_m[1],
                )
                distance = math.hypot(*delta)
                alignment = (
                    (vector[0] * delta[0] + vector[1] * delta[1]) / distance
                    if distance > 1.0e-9
                    else -1.0
                )
                check(
                    f"{entity.entity_id}_faces_{entity.facing_target_entity_id}",
                    alignment >= math.cos(math.radians(1.0)),
                    f"cosine_alignment={alignment:.9f}",
                    [entity.entity_id, entity.facing_target_entity_id],
                )
            if entity.near_entity_id:
                anchor = entity_by_id[entity.near_entity_id]
                delta_x = entity.center_xy_m[0] - anchor.center_xy_m[0]
                delta_y = entity.center_xy_m[1] - anchor.center_xy_m[1]
                distance = math.hypot(delta_x, delta_y)
                if entity.near_distance_m:
                    check(
                        f"{entity.entity_id}_distance_to_{entity.near_entity_id}",
                        (
                            entity.near_distance_m[0] - 1.0e-6
                            <= distance
                            <= entity.near_distance_m[1] + 1.0e-6
                        ),
                        f"distance_m={distance:.6f}; range={entity.near_distance_m}",
                        [entity.entity_id, entity.near_entity_id],
                    )
                if entity.relative_to_anchor:
                    check(
                        f"{entity.entity_id}_{entity.relative_to_anchor}_of_"
                        f"{entity.near_entity_id}",
                        _relation_satisfied(
                            entity.center_xy_m,
                            FurnitureAssetChoice(
                                entity_id=entity.entity_id,
                                asset_id=entity.asset_id or "asset",
                                zone_id=entity.zone_id,
                                semantic_role=entity.display_name or entity.entity_id,
                                near_entity_id=entity.near_entity_id,
                                near_distance_m=entity.near_distance_m,
                                relative_to_anchor=entity.relative_to_anchor,
                            ),
                            {entity.near_entity_id: anchor.center_xy_m},
                        ),
                        (
                            f"delta=({delta_x:.6f},{delta_y:.6f}); "
                            f"relation={entity.relative_to_anchor}"
                        ),
                        [entity.entity_id, entity.near_entity_id],
                    )
        if descriptor is not None:
            source = Path(descriptor.canonical_path)
            identity_ok = (
                descriptor.status == "ACTIVE"
                and descriptor.sha256 == entity.asset_sha256
                and source.is_file()
                and _sha256_file(source) == entity.asset_sha256
            )
            check(
                f"{entity.entity_id}_asset_identity_locked",
                identity_ok,
                f"asset_id={entity.asset_id}; sha256={entity.asset_sha256}",
                [entity.entity_id],
            )
            scale_ok = (
                descriptor.uniform_scale_range[0]
                <= entity.canonical_uniform_scale
                <= descriptor.uniform_scale_range[1]
            )
            check(
                f"{entity.entity_id}_uniform_scale_only",
                scale_ok,
                f"scale={entity.canonical_uniform_scale}; allowed={descriptor.uniform_scale_range}",
                [entity.entity_id],
            )
            if front_aware and front_required:
                if entity.functional_front_source:
                    check(
                        f"{entity.entity_id}_functional_front_certificate_complete",
                        (
                            entity.functional_front_semantics is not None
                            and (entity.functional_front_confidence or 0.0) >= 0.85
                            and bool(entity.functional_front_evidence)
                        ),
                        (
                            f"semantics={entity.functional_front_semantics}; "
                            f"source={entity.functional_front_source}; "
                            f"confidence={entity.functional_front_confidence}"
                        ),
                        [entity.entity_id],
                    )
                else:
                    descriptor_front_axis = effective_functional_front_axis(descriptor)
                    check(
                        f"{entity.entity_id}_front_axis_matches_descriptor",
                        entity.canonical_front_axis == descriptor_front_axis,
                        (
                            f"layout={entity.canonical_front_axis}; "
                            f"descriptor={descriptor_front_axis}"
                        ),
                        [entity.entity_id],
                    )
    top_level = [entity for entity in spec.entities if not entity.parent_entity_id]
    for index, left in enumerate(top_level):
        left_shape = Polygon(left.layout_reserve_envelope_xy_m)
        for right in top_level[index + 1 :]:
            right_shape = Polygon(right.layout_reserve_envelope_xy_m)
            left_choice = FurnitureAssetChoice(
                entity_id=left.entity_id,
                asset_id=left.asset_id or "asset",
                zone_id=left.zone_id,
                semantic_role=left.display_name or left.entity_id,
                near_entity_id=left.near_entity_id,
                relative_to_anchor=left.relative_to_anchor,
                face_entity_id=left.facing_target_entity_id,
            )
            right_choice = FurnitureAssetChoice(
                entity_id=right.entity_id,
                asset_id=right.asset_id or "asset",
                zone_id=right.zone_id,
                semantic_role=right.display_name or right.entity_id,
                near_entity_id=right.near_entity_id,
                relative_to_anchor=right.relative_to_anchor,
                face_entity_id=right.facing_target_entity_id,
            )
            if _choices_share_functional_group(left_choice, right_choice):
                overlap = Polygon(left.collision_footprint_xy_m).intersection(
                    Polygon(right.collision_footprint_xy_m)
                ).area
                check_id = f"functional_group_collision_free_{left.entity_id}_{right.entity_id}"
                details = f"physical_overlap_m2={overlap:.8f}; reserve_overlap_allowed=true"
            else:
                overlap = left_shape.intersection(right_shape).area
                check_id = f"no_reserve_overlap_{left.entity_id}_{right.entity_id}"
                details = f"overlap_m2={overlap:.8f}"
            check(
                check_id,
                overlap <= 1.0e-8,
                details,
                [left.entity_id, right.entity_id],
            )
    for entity in spec.entities:
        if not entity.parent_entity_id:
            continue
        parent = entity_by_id[entity.parent_entity_id]
        supported = (
            Polygon(parent.visual_footprint_xy_m)
            .buffer(1.0e-6)
            .covers(Polygon(entity.visual_footprint_xy_m))
        )
        check(
            f"{entity.entity_id}_supported_by_{parent.entity_id}",
            supported,
            "child visual footprint must lie on parent support envelope",
            [entity.entity_id, parent.entity_id],
        )
    failures = [check.check_id for check in checks if not check.passed]
    return AssetFirstValidationReport(passed=not failures, checks=checks, failures=failures)


def render_rich_blueprint(
    spec: MetricLayoutSpec,
    descriptors: dict[str, AssetDescriptor],
    output_path: Path,
    *,
    title: str,
    task: dict[str, Any] | None = None,
) -> Path:
    width_px, height_px = 2200, 1400
    plan_left, plan_top, plan_right, plan_bottom = 80, 145, 1360, 1320
    legend_left = 1420
    image = Image.new("RGB", (width_px, height_px), (248, 246, 239))
    draw = ImageDraw.Draw(image, "RGBA")
    draw.text((80, 45), title, fill=(25, 38, 35, 255), stroke_width=1)
    draw.text(
        (80, 88),
        "Metric truth: metric_layout_spec.json · 1.2 m route · visual / collision / operation",
        fill=(66, 79, 75, 255),
    )
    room = Polygon(spec.room_polygon_xy_m)
    min_x, min_y, max_x, max_y = room.bounds
    scale = min(
        (plan_right - plan_left) / (max_x - min_x), (plan_bottom - plan_top) / (max_y - min_y)
    )

    def pixel(point: Point2) -> tuple[float, float]:
        return (
            plan_left + (point[0] - min_x) * scale,
            plan_bottom - (point[1] - min_y) * scale,
        )

    palette = [(222, 232, 224, 125), (232, 221, 207, 125), (216, 226, 235, 125)]
    for index, zone in enumerate(spec.zones):
        draw.polygon(
            [pixel(point) for point in zone.polygon_xy_m], fill=palette[index % len(palette)]
        )
        center = Polygon(zone.polygon_xy_m).centroid
        draw.text(pixel((center.x, center.y)), zone.zone_id, fill=(79, 92, 87, 210))
    draw.polygon(
        [pixel(point) for point in spec.route_polygon_xy_m],
        fill=(91, 164, 180, 95),
        outline=(39, 118, 137, 230),
        width=4,
    )
    draw.text(pixel(spec.robot_start_xy_m), "ROBOT START", fill=(13, 84, 102, 255))
    if task:
        task_route = [tuple(point) for point in task.get("route_waypoints_xy_m", [])]
        if len(task_route) >= 2:
            draw.line(
                [pixel(point) for point in task_route],
                fill=(20, 131, 211, 235),
                width=8,
                joint="curve",
            )
        pick_xy = tuple(task["pick"]["position_xyz_m"][:2])
        place_xy = tuple(task["place"]["position_xyz_m"][:2])
        for point, label, color in (
            (pick_xy, "PICK", (40, 168, 92, 255)),
            (place_xy, "PLACE", (235, 132, 31, 255)),
        ):
            center = pixel(point)
            draw.ellipse(
                (center[0] - 12, center[1] - 12, center[0] + 12, center[1] + 12),
                outline=color,
                width=7,
            )
            draw.text((center[0] + 15, center[1] - 10), label, fill=color)
    for region in spec.keep_out_regions:
        draw.polygon(
            [pixel(point) for point in region.polygon_xy_m],
            fill=(216, 92, 76, 65),
            outline=(177, 55, 42, 230),
            width=3,
        )
        draw.text(
            pixel(region.polygon_xy_m[0]),
            f"{region.kind.upper()} {region.region_id}",
            fill=(139, 43, 32, 255),
        )
    colors = [(52, 91, 83), (126, 91, 52), (74, 82, 126), (120, 65, 91)]
    for index, entity in enumerate(spec.entities):
        entity_color = colors[index % len(colors)]
        draw.polygon(
            [pixel(point) for point in entity.visual_footprint_xy_m],
            fill=(*entity_color, 165),
            outline=(*entity_color, 255),
            width=3,
        )
        draw.line(
            [pixel(point) for point in entity.collision_footprint_xy_m]
            + [pixel(entity.collision_footprint_xy_m[0])],
            fill=(190, 67, 49, 230),
            width=2,
        )
        if entity.operational_clearance_polygon_xy_m:
            draw.line(
                [pixel(point) for point in entity.operational_clearance_polygon_xy_m]
                + [pixel(entity.operational_clearance_polygon_xy_m[0])],
                fill=(223, 142, 42, 220),
                width=4,
            )
        center_px = pixel(entity.center_xy_m)
        draw.ellipse(
            (center_px[0] - 5, center_px[1] - 5, center_px[0] + 5, center_px[1] + 5),
            fill=(20, 25, 24, 255),
        )
        draw.text((center_px[0] + 7, center_px[1] - 12), entity.entity_id, fill=(22, 28, 26, 255))
    draw.line(
        [pixel(point) for point in spec.room_polygon_xy_m] + [pixel(spec.room_polygon_xy_m[0])],
        fill=(25, 34, 31, 255),
        width=9,
    )
    legend_title = "ASSET-LOCKED ENTITIES"
    if task:
        legend_title += f" · {task['task_id']}"
    draw.text((legend_left, 82), legend_title, fill=(26, 39, 36, 255), stroke_width=1)
    row_height = 108
    for index, entity in enumerate(spec.entities):
        descriptor = descriptors[entity.asset_id or ""]
        y = 130 + index * row_height
        if y + row_height > height_px:
            break
        thumbnail = Image.open(descriptor.thumbnail).convert("RGB")
        thumbnail.thumbnail((86, 86))
        image.paste(thumbnail, (legend_left, y + 6))
        x = legend_left + 102
        dimensions = entity.dimensions_m or (0.0, 0.0, 0.0)
        lines = [
            f"{entity.entity_id}  |  {descriptor.category} · {descriptor.display_name[:42]}",
            f"asset_id: {descriptor.asset_id[:68]}",
            (
                f"{dimensions[0]:.2f} × {dimensions[1]:.2f} × {dimensions[2]:.2f} m   "
                f"yaw {entity.yaw_deg:.0f}°"
            ),
            (
                f"support {descriptor.support_type}   "
                f"quality {descriptor.quality.overall}/100   ACTIVE"
            ),
        ]
        for line_index, text in enumerate(lines):
            draw.text((x, y + 5 + line_index * 22), text, fill=(36, 46, 43, 255))
        draw.line(
            (legend_left, y + 101, width_px - 60, y + 101), fill=(188, 183, 169, 180), width=1
        )
    draw.rectangle((1520, 1290, 1570, 1310), fill=(52, 91, 83, 165))
    draw.text((1580, 1286), "visual", fill=(45, 55, 52, 255))
    draw.line((1680, 1300, 1730, 1300), fill=(190, 67, 49, 255), width=3)
    draw.text((1740, 1286), "collision", fill=(45, 55, 52, 255))
    draw.line((1880, 1300, 1930, 1300), fill=(223, 142, 42, 255), width=4)
    draw.text((1940, 1286), "operation", fill=(45, 55, 52, 255))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(output_path.suffix + ".tmp")
    image.save(temporary, format="PNG", optimize=True)
    temporary.replace(output_path)
    return output_path


def finalize_layout_blueprint_identity(
    spec: MetricLayoutSpec, blueprint_path: Path
) -> MetricLayoutSpec:
    payload = spec.model_dump(mode="json")
    payload["source_blueprint"] = blueprint_path.name
    payload["source_blueprint_sha256"] = _sha256_file(blueprint_path)
    payload["layout_truth_sha256"] = _canonical_sha256({**payload, "layout_truth_sha256": None})
    return MetricLayoutSpec.model_validate(payload)
