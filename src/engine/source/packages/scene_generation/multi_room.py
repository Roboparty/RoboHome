from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely import affinity  # type: ignore[import-untyped]
from shapely.geometry import (  # type: ignore[import-untyped]
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    Point,
    Polygon,
    box,
)
from shapely.ops import unary_union  # type: ignore[import-untyped]

from packages.scene_generation.metric_layout import (
    MetricEntityLayout,
    MetricKeepOutRegion,
    NaturalPerturbationPolicy,
    Point2,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


def _polygon(points: list[Point2], *, label: str) -> Polygon:
    polygon = Polygon(points)
    if not polygon.is_valid or polygon.is_empty or polygon.area <= 1.0e-8:
        raise ValueError(f"{label} must be a valid non-empty polygon")
    return polygon


def _segment(points: tuple[Point2, Point2], *, label: str) -> LineString:
    line = LineString(points)
    if not line.is_valid or line.length <= 1.0e-8:
        raise ValueError(f"{label} must be a valid non-zero segment")
    return line


def _line_parts(value: Any) -> list[LineString]:
    if isinstance(value, LineString):
        return [value]
    if isinstance(value, (MultiLineString, GeometryCollection)):
        return [part for child in value.geoms for part in _line_parts(child)]
    return []


def _polygon_parts(value: Any) -> list[Polygon]:
    if isinstance(value, Polygon):
        return [value]
    if isinstance(value, (MultiPolygon, GeometryCollection)):
        return [part for child in value.geoms for part in _polygon_parts(child)]
    return []


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _oriented_footprint(entity: MetricEntityLayout) -> Polygon:
    if entity.layout_reserve_envelope_xy_m:
        return _polygon(
            entity.layout_reserve_envelope_xy_m,
            label=f"{entity.entity_id} layout reserve envelope",
        )
    local = box(
        -entity.footprint_m[0] / 2.0,
        -entity.footprint_m[1] / 2.0,
        entity.footprint_m[0] / 2.0,
        entity.footprint_m[1] / 2.0,
    )
    rotated = affinity.rotate(local, entity.yaw_deg, origin=(0.0, 0.0))
    return affinity.translate(
        rotated,
        xoff=entity.center_xy_m[0],
        yoff=entity.center_xy_m[1],
    )


class MetricRoom(_StrictModel):
    room_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    room_type: str = Field(min_length=1)
    floor_polygon_xy_m: list[Point2] = Field(min_length=3)
    height_m: float = Field(default=2.8, gt=0.0)
    floor_elevation_m: float = 0.0

    @model_validator(mode="after")
    def validate_geometry(self) -> MetricRoom:
        _polygon(self.floor_polygon_xy_m, label=f"room {self.room_id}")
        if not math.isfinite(self.height_m) or not math.isfinite(self.floor_elevation_m):
            raise ValueError(f"room {self.room_id} height/elevation must be finite")
        return self


class MultiRoomMetricZone(_StrictModel):
    zone_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    room_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    polygon_xy_m: list[Point2] = Field(min_length=3)

    @model_validator(mode="after")
    def validate_polygon(self) -> MultiRoomMetricZone:
        _polygon(self.polygon_xy_m, label=f"zone {self.zone_id}")
        return self


class MetricPortal(_StrictModel):
    portal_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    kind: Literal["door", "open_passage"] = "door"
    room_a_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    room_b_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    opening_segment_xy_m: tuple[Point2, Point2]
    clear_width_m: float = Field(gt=0.0)
    clear_height_m: float = Field(default=2.1, gt=0.0)
    wall_thickness_m: float = Field(default=0.10, gt=0.0)
    traversable: Literal[True] = True
    hinge_side: Literal["left", "right"] | None = None
    swing_room_id: str | None = None
    swing_polygon_xy_m: list[Point2] = Field(default_factory=list)
    door_open_angle_deg: float = Field(default=90.0, ge=30.0, le=120.0)
    initial_open_fraction: float = Field(default=1.0, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_portal(self) -> MetricPortal:
        if self.room_a_id == self.room_b_id:
            raise ValueError(f"portal {self.portal_id} must connect two different rooms")
        line = _segment(self.opening_segment_xy_m, label=f"portal {self.portal_id}")
        if abs(line.length - self.clear_width_m) > 1.0e-5:
            raise ValueError(
                f"portal {self.portal_id} clear width differs from its opening segment"
            )
        if self.kind == "door":
            if self.hinge_side is None or self.swing_room_id is None:
                raise ValueError(f"door portal {self.portal_id} requires hinge and swing room")
            if self.swing_room_id not in {self.room_a_id, self.room_b_id}:
                raise ValueError(f"door portal {self.portal_id} swing room is not connected")
            if not self.swing_polygon_xy_m:
                raise ValueError(f"door portal {self.portal_id} requires a sweep polygon")
            _polygon(
                self.swing_polygon_xy_m,
                label=f"door portal {self.portal_id} sweep",
            )
        elif (
            any(value is not None for value in (self.hinge_side, self.swing_room_id))
            or self.swing_polygon_xy_m
        ):
            raise ValueError("open passages cannot declare door hinge/sweep fields")
        return self


def portal_midpoint(portal: MetricPortal) -> Point:
    return _segment(
        portal.opening_segment_xy_m,
        label=f"portal {portal.portal_id}",
    ).interpolate(0.5, normalized=True)


def _rotate(vector: Point2, angle_deg: float) -> Point2:
    angle = math.radians(angle_deg)
    cosine = math.cos(angle)
    sine = math.sin(angle)
    return (
        vector[0] * cosine - vector[1] * sine,
        vector[0] * sine + vector[1] * cosine,
    )


def _door_hinge_and_vector(portal: MetricPortal) -> tuple[Point2, Point2]:
    start, end = portal.opening_segment_xy_m
    if portal.hinge_side == "left":
        return start, (end[0] - start[0], end[1] - start[1])
    return end, (start[0] - end[0], start[1] - end[1])


def _door_rotation_sign(portal: MetricPortal, swing_room: Polygon) -> float:
    hinge, closed = _door_hinge_and_vector(portal)
    candidates: list[tuple[bool, float, float]] = []
    for sign in (-1.0, 1.0):
        opened = _rotate(closed, sign * portal.door_open_angle_deg)
        center = Point(hinge[0] + opened[0] / 2.0, hinge[1] + opened[1] / 2.0)
        candidates.append(
            (
                swing_room.buffer(1.0e-6).covers(center),
                center.distance(swing_room.centroid),
                sign,
            )
        )
    inside = [candidate for candidate in candidates if candidate[0]]
    if not inside:
        raise ValueError(f"door {portal.portal_id} cannot swing into {portal.swing_room_id}")
    return min(inside, key=lambda item: item[1])[2]


def door_swing_polygon(
    *,
    opening_segment_xy_m: tuple[Point2, Point2],
    hinge_side: Literal["left", "right"],
    open_angle_deg: float,
    swing_room: Polygon,
    portal_id: str,
) -> list[Point2]:
    temporary = MetricPortal.model_construct(
        portal_id=portal_id,
        kind="door",
        room_a_id="room_a",
        room_b_id="room_b",
        opening_segment_xy_m=opening_segment_xy_m,
        clear_width_m=LineString(opening_segment_xy_m).length,
        clear_height_m=2.1,
        wall_thickness_m=0.1,
        traversable=True,
        hinge_side=hinge_side,
        swing_room_id="room_a",
        swing_polygon_xy_m=[(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)],
        door_open_angle_deg=open_angle_deg,
        initial_open_fraction=1.0,
    )
    hinge, closed = _door_hinge_and_vector(temporary)
    sign = _door_rotation_sign(temporary, swing_room)
    steps = max(8, int(math.ceil(open_angle_deg / 7.5)))
    points: list[Point2] = [hinge]
    for index in range(steps + 1):
        vector = _rotate(closed, sign * open_angle_deg * index / steps)
        points.append((hinge[0] + vector[0], hinge[1] + vector[1]))
    sweep = Polygon(points).buffer(0.015, join_style="mitre")
    if not swing_room.buffer(0.025).covers(sweep):
        raise ValueError(f"door {portal_id} sweep leaves its declared swing room")
    return [(float(x), float(y)) for x, y in list(sweep.exterior.coords)[:-1]]


def door_leaf_polygon(portal: MetricPortal, swing_room: Polygon) -> Polygon:
    if portal.kind != "door":
        raise ValueError("door leaf geometry requires a door portal")
    hinge, closed = _door_hinge_and_vector(portal)
    sign = _door_rotation_sign(portal, swing_room)
    opened = _rotate(
        closed,
        sign * portal.door_open_angle_deg * portal.initial_open_fraction,
    )
    end = (hinge[0] + opened[0], hinge[1] + opened[1])
    return LineString([hinge, end]).buffer(
        portal.wall_thickness_m * 0.22,
        cap_style=2,
    )


@dataclass(frozen=True, slots=True)
class WallRun:
    start_xy_m: Point2
    end_xy_m: Point2
    floor_elevation_m: float
    height_m: float


class MultiRoomMetricLayoutSpec(_StrictModel):
    """Metric V3 building truth with explicit rooms, portals, and route topology."""

    schema_version: Literal["3.0"] = "3.0"
    coordinate_system: Literal["building_world_xy_metres_x_east_y_north"] = (
        "building_world_xy_metres_x_east_y_north"
    )
    source_blueprint: str
    source_blueprint_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_hints_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rooms: list[MetricRoom] = Field(min_length=2)
    portals: list[MetricPortal] = Field(min_length=1)
    zones: list[MultiRoomMetricZone] = Field(min_length=2)
    entities: list[MetricEntityLayout] = Field(min_length=1)
    keep_out_regions: list[MetricKeepOutRegion] = Field(default_factory=list)
    route_width_m: float = Field(default=0.85, ge=0.75)
    robot_id: str | None = None
    robot_constraints_enabled: bool = True
    route_polygon_xy_m: list[Point2] = Field(min_length=3)
    route_room_ids: list[str] = Field(min_length=2)
    route_portal_ids: list[str] = Field(min_length=1)
    robot_start_xy_m: Point2
    robot_start_room_id: str
    wall_thickness_m: float = Field(default=0.10, gt=0.0, le=0.30)
    footprint_tolerance_m: float = Field(default=0.08, ge=0.0, le=0.5)
    require_explicit_room_ownership: Literal[True] = True
    require_connected_room_graph: Literal[True] = True
    require_portal_bound_route: Literal[True] = True
    require_door_sweep_clearance: Literal[True] = True
    require_no_furniture_overlap: Literal[True] = True
    require_route_clearance: Literal[True] = True
    natural_perturbation: NaturalPerturbationPolicy = Field(
        default_factory=NaturalPerturbationPolicy
    )
    asset_binding_mode: Literal["proxy", "asset_first"] = "proxy"
    asset_descriptor_index: str | None = None
    asset_selection_path: str | None = None
    asset_selection_sha256: str | None = None
    layout_truth_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    room_shell_source: Literal["multi_room_metric_layout_spec"] = "multi_room_metric_layout_spec"
    furniture_agent_pose_authority: Literal["none"] = "none"
    coordinate_solver: str = "metric_v3_multi_room_front_aware"

    @model_validator(mode="after")
    def validate_building(self) -> MultiRoomMetricLayoutSpec:
        tolerance = 1.0e-6
        if self.robot_constraints_enabled:
            from packages.robots.task_constraints import get_task_constraints
            minimum_width = max(.75, get_task_constraints(self.robot_id)["carry_corridor_width_m"])
            if self.route_width_m < minimum_width:
                raise ValueError(f"robot_constraints:route_width:{self.route_width_m}<{minimum_width}")
        room_ids = [room.room_id for room in self.rooms]
        if len(room_ids) != len(set(room_ids)):
            raise ValueError("multi-room room IDs must be unique")
        room_by_id = {room.room_id: room for room in self.rooms}
        room_polygons = {
            room.room_id: _polygon(
                room.floor_polygon_xy_m,
                label=f"room {room.room_id}",
            )
            for room in self.rooms
        }
        for index, room_a in enumerate(self.rooms):
            for room_b in self.rooms[index + 1 :]:
                overlap = (
                    room_polygons[room_a.room_id].intersection(room_polygons[room_b.room_id]).area
                )
                if overlap > tolerance:
                    raise ValueError(f"rooms overlap: {room_a.room_id}, {room_b.room_id}")

        portal_ids = [portal.portal_id for portal in self.portals]
        if len(portal_ids) != len(set(portal_ids)):
            raise ValueError("multi-room portal IDs must be unique")
        portal_by_id = {portal.portal_id: portal for portal in self.portals}
        adjacency: dict[str, set[str]] = {room_id: set() for room_id in room_ids}
        for portal in self.portals:
            if unknown := {portal.room_a_id, portal.room_b_id} - set(room_ids):
                raise ValueError(
                    f"portal {portal.portal_id} references unknown rooms: {sorted(unknown)}"
                )
            room_a = room_polygons[portal.room_a_id]
            room_b = room_polygons[portal.room_b_id]
            shared = room_a.boundary.intersection(room_b.boundary)
            opening = _segment(
                portal.opening_segment_xy_m,
                label=f"portal {portal.portal_id}",
            )
            if shared.length + tolerance < portal.clear_width_m or not shared.buffer(
                tolerance,
                cap_style=2,
            ).covers(opening):
                raise ValueError(
                    f"portal {portal.portal_id} is not contained by a shared room boundary"
                )
            if (
                abs(
                    room_by_id[portal.room_a_id].floor_elevation_m
                    - room_by_id[portal.room_b_id].floor_elevation_m
                )
                > 0.02
            ):
                raise ValueError(
                    f"portal {portal.portal_id} connects incompatible floor elevations"
                )
            if portal.clear_width_m + tolerance < self.route_width_m:
                raise ValueError(f"portal {portal.portal_id} is narrower than the required route")
            if portal.clear_height_m > min(
                room_by_id[portal.room_a_id].height_m,
                room_by_id[portal.room_b_id].height_m,
            ):
                raise ValueError(f"portal {portal.portal_id} is taller than its rooms")
            if portal.kind == "door":
                swing_room = room_polygons[portal.swing_room_id or ""]
                sweep = _polygon(
                    portal.swing_polygon_xy_m,
                    label=f"door portal {portal.portal_id} sweep",
                )
                if not swing_room.buffer(0.025).covers(sweep):
                    raise ValueError(f"door {portal.portal_id} sweep leaves {portal.swing_room_id}")
            adjacency[portal.room_a_id].add(portal.room_b_id)
            adjacency[portal.room_b_id].add(portal.room_a_id)

        visited: set[str] = set()
        pending = [room_ids[0]]
        while pending:
            room_id = pending.pop()
            if room_id in visited:
                continue
            visited.add(room_id)
            pending.extend(adjacency[room_id] - visited)
        if visited != set(room_ids):
            raise ValueError(
                f"multi-room topology is disconnected: {sorted(set(room_ids) - visited)}"
            )

        building = unary_union(list(room_polygons.values()))
        if not isinstance(building, Polygon):
            raise ValueError("multi-room floor union must form one connected building polygon")

        zone_ids = [zone.zone_id for zone in self.zones]
        if len(zone_ids) != len(set(zone_ids)):
            raise ValueError("multi-room zone IDs must be unique")
        zone_by_id = {zone.zone_id: zone for zone in self.zones}
        for zone in self.zones:
            if zone.room_id not in room_by_id:
                raise ValueError(f"zone {zone.zone_id} references an unknown room")
            value = _polygon(zone.polygon_xy_m, label=f"zone {zone.zone_id}")
            if not room_polygons[zone.room_id].buffer(tolerance).covers(value):
                raise ValueError(f"zone {zone.zone_id} leaves room {zone.room_id}")

        entity_ids = [entity.entity_id for entity in self.entities]
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError("multi-room entity IDs must be unique")
        known_entities = set(entity_ids)
        root_footprints: dict[str, Polygon] = {}
        for entity in self.entities:
            if entity.zone_id not in zone_by_id:
                raise ValueError(f"entity {entity.entity_id} references an unknown zone")
            zone = zone_by_id[entity.zone_id]
            if entity.room_id != zone.room_id:
                raise ValueError(f"entity {entity.entity_id} room ownership differs from its zone")
            declared_zone = _polygon(
                entity.zone_polygon_xy_m,
                label=f"entity {entity.entity_id} zone",
            )
            actual_zone = _polygon(zone.polygon_xy_m, label=f"zone {zone.zone_id}")
            if not actual_zone.equals_exact(declared_zone, tolerance=1.0e-8):
                raise ValueError(f"entity {entity.entity_id} zone polygon differs from zone")
            footprint = _oriented_footprint(entity)
            if not room_polygons[zone.room_id].buffer(tolerance).covers(footprint):
                raise ValueError(f"entity {entity.entity_id} leaves room {zone.room_id}")
            if entity.parent_entity_id is None:
                root_footprints[entity.entity_id] = footprint
        if unknown := {
            entity.parent_entity_id
            for entity in self.entities
            if entity.parent_entity_id and entity.parent_entity_id not in known_entities
        }:
            raise ValueError(f"multi-room entity parents are unknown: {sorted(unknown)}")
        if unknown := {
            entity.facing_target_entity_id
            for entity in self.entities
            if entity.facing_target_entity_id
            and entity.facing_target_entity_id not in known_entities
        }:
            raise ValueError(f"multi-room facing targets are unknown: {sorted(unknown)}")
        if unknown := {
            entity.near_entity_id
            for entity in self.entities
            if entity.near_entity_id and entity.near_entity_id not in known_entities
        }:
            raise ValueError(f"multi-room near targets are unknown: {sorted(unknown)}")

        root_items = sorted(root_footprints.items())
        for index, (entity_a, footprint_a) in enumerate(root_items):
            for entity_b, footprint_b in root_items[index + 1 :]:
                if footprint_a.intersection(footprint_b).area > tolerance:
                    raise ValueError(f"root furniture overlaps: {entity_a}, {entity_b}")

        route = _polygon(self.route_polygon_xy_m, label="multi-room route")
        if not building.buffer(tolerance).covers(route):
            raise ValueError("multi-room route leaves the building floor union")
        if self.robot_start_room_id not in room_by_id:
            raise ValueError("robot start room is unknown")
        start = Point(self.robot_start_xy_m)
        if not route.buffer(tolerance).covers(start):
            raise ValueError("multi-room robot start must lie on the route")
        if not room_polygons[self.robot_start_room_id].buffer(tolerance).covers(start):
            raise ValueError("robot start does not lie in robot_start_room_id")
        if self.route_room_ids[0] != self.robot_start_room_id:
            raise ValueError("route_room_ids must begin at robot_start_room_id")
        if len(self.route_portal_ids) != len(self.route_room_ids) - 1:
            raise ValueError("route portal sequence must connect every route room transition")
        if unknown := set(self.route_room_ids) - set(room_ids):
            raise ValueError(f"route references unknown rooms: {sorted(unknown)}")
        if unknown := set(self.route_portal_ids) - set(portal_ids):
            raise ValueError(f"route references unknown portals: {sorted(unknown)}")
        for index, portal_id in enumerate(self.route_portal_ids):
            expected_rooms = {
                self.route_room_ids[index],
                self.route_room_ids[index + 1],
            }
            portal = portal_by_id[portal_id]
            if {portal.room_a_id, portal.room_b_id} != expected_rooms:
                raise ValueError(f"route portal {portal_id} does not connect its consecutive rooms")
            if not route.buffer(tolerance).covers(portal_midpoint(portal)):
                raise ValueError(f"route does not pass through portal {portal_id}")
            shared = room_polygons[portal.room_a_id].boundary.intersection(
                room_polygons[portal.room_b_id].boundary
            )
            crossing = route.intersection(shared)
            opening = LineString(portal.opening_segment_xy_m)
            if crossing.is_empty or not opening.buffer(
                tolerance,
                cap_style=2,
            ).covers(crossing):
                raise ValueError(
                    f"route crosses a solid shared wall outside portal {portal_id}"
                )
        for room_id in self.route_room_ids:
            if route.intersection(room_polygons[room_id]).area <= tolerance:
                raise ValueError(f"route does not enter room {room_id}")
        for entity_id, footprint in root_footprints.items():
            if route.intersection(footprint).area > tolerance:
                raise ValueError(f"route intersects root furniture: {entity_id}")
        for portal in self.portals:
            if portal.kind != "door":
                continue
            swing_room = room_polygons[portal.swing_room_id or ""]
            leaf = door_leaf_polygon(portal, swing_room)
            if route.intersection(leaf).area > tolerance:
                raise ValueError(f"open door leaf blocks route: {portal.portal_id}")
            sweep = _polygon(
                portal.swing_polygon_xy_m,
                label=f"door portal {portal.portal_id} sweep",
            )
            for entity_id, footprint in root_footprints.items():
                if sweep.intersection(footprint).area > tolerance:
                    raise ValueError(
                        f"door {portal.portal_id} sweep intersects root furniture: {entity_id}"
                    )

        if self.asset_binding_mode == "asset_first":
            if not self.asset_descriptor_index:
                raise ValueError("asset-first multi-room layout requires descriptor index")
            if not self.asset_selection_path or not self.asset_selection_sha256:
                raise ValueError("asset-first multi-room layout requires frozen selection")
            for entity in self.entities:
                required_values = {
                    "asset_id": entity.asset_id,
                    "asset_sha256": entity.asset_sha256,
                    "asset_descriptor_ref": entity.asset_descriptor_ref,
                    "dimensions_m": entity.dimensions_m,
                    "category": entity.category,
                    "display_name": entity.display_name,
                    "asset_status": entity.asset_status,
                    "layout_reserve_envelope_xy_m": entity.layout_reserve_envelope_xy_m,
                }
                missing = [key for key, value in required_values.items() if not value]
                if missing or not entity.asset_locked:
                    raise ValueError(
                        f"{entity.entity_id}: incomplete multi-room asset binding: {missing}"
                    )
        return self

    @property
    def room_by_id(self) -> dict[str, MetricRoom]:
        return {room.room_id: room for room in self.rooms}

    @property
    def zone_by_id(self) -> dict[str, MultiRoomMetricZone]:
        return {zone.zone_id: zone for zone in self.zones}

    @property
    def entity_by_id(self) -> dict[str, MetricEntityLayout]:
        return {entity.entity_id: entity for entity in self.entities}

    @property
    def building_polygon(self) -> Polygon:
        value = unary_union([Polygon(room.floor_polygon_xy_m) for room in self.rooms])
        if not isinstance(value, Polygon):
            raise ValueError("multi-room building polygon is not connected")
        return value

    @property
    def room_dimensions_m(self) -> tuple[float, float, float]:
        minimum_x, minimum_y, maximum_x, maximum_y = self.building_polygon.bounds
        return (
            maximum_x - minimum_x,
            maximum_y - minimum_y,
            max(room.floor_elevation_m + room.height_m for room in self.rooms),
        )

    @property
    def room_polygon_mode(self) -> Literal["multi_room_union"]:
        return "multi_room_union"

    @property
    def room_polygon_xy_m(self) -> list[Point2]:
        return [(float(x), float(y)) for x, y in list(self.building_polygon.exterior.coords)[:-1]]


def multi_room_wall_runs(layout: MultiRoomMetricLayoutSpec) -> list[WallRun]:
    boundaries = unary_union([Polygon(room.floor_polygon_xy_m).boundary for room in layout.rooms])
    cuts = unary_union(
        [
            LineString(portal.opening_segment_xy_m).buffer(
                max(1.0e-5, layout.wall_thickness_m * 1.0e-3),
                cap_style=2,
            )
            for portal in layout.portals
        ]
    )
    remaining = boundaries.difference(cuts)
    room_polygons = {room.room_id: Polygon(room.floor_polygon_xy_m) for room in layout.rooms}
    runs: list[WallRun] = []
    for line in _line_parts(remaining):
        coordinates = list(line.coords)
        for start, end in zip(coordinates, coordinates[1:], strict=False):
            segment = LineString([start, end])
            if segment.length <= 0.015:
                continue
            midpoint = segment.interpolate(0.5, normalized=True)
            owners = [
                room
                for room in layout.rooms
                if room_polygons[room.room_id].boundary.distance(midpoint) <= 1.0e-5
            ]
            if not owners:
                raise ValueError("wall run has no owning room")
            runs.append(
                WallRun(
                    start_xy_m=(float(start[0]), float(start[1])),
                    end_xy_m=(float(end[0]), float(end[1])),
                    floor_elevation_m=max(room.floor_elevation_m for room in owners),
                    height_m=min(room.height_m for room in owners),
                )
            )
    return sorted(
        runs,
        key=lambda item: (
            round(item.start_xy_m[0], 8),
            round(item.start_xy_m[1], 8),
            round(item.end_xy_m[0], 8),
            round(item.end_xy_m[1], 8),
        ),
    )


def build_multi_room_validation_report(
    layout: MultiRoomMetricLayoutSpec,
) -> dict[str, Any]:
    adjacency: dict[str, set[str]] = {room.room_id: set() for room in layout.rooms}
    portal_checks: dict[str, bool] = {}
    room_polygons = {room.room_id: Polygon(room.floor_polygon_xy_m) for room in layout.rooms}
    for portal in layout.portals:
        adjacency[portal.room_a_id].add(portal.room_b_id)
        adjacency[portal.room_b_id].add(portal.room_a_id)
        shared = room_polygons[portal.room_a_id].boundary.intersection(
            room_polygons[portal.room_b_id].boundary
        )
        portal_checks[portal.portal_id] = shared.buffer(1.0e-6).covers(
            LineString(portal.opening_segment_xy_m)
        )
    visited: set[str] = set()
    pending = [layout.rooms[0].room_id]
    while pending:
        room_id = pending.pop()
        if room_id in visited:
            continue
        visited.add(room_id)
        pending.extend(adjacency[room_id] - visited)

    root_footprints = {
        entity.entity_id: _oriented_footprint(entity)
        for entity in layout.entities
        if entity.parent_entity_id is None
    }
    root_items = sorted(root_footprints.items())
    furniture_non_overlap = all(
        first.intersection(second).area <= 1.0e-6
        for index, (_first_id, first) in enumerate(root_items)
        for _second_id, second in root_items[index + 1 :]
    )
    route = Polygon(layout.route_polygon_xy_m)
    building = unary_union(list(room_polygons.values()))
    wall_runs = multi_room_wall_runs(layout)
    opening_checks = {
        portal.portal_id: all(
            LineString((run.start_xy_m, run.end_xy_m)).distance(portal_midpoint(portal))
            >= portal.clear_width_m / 2.0 - 1.0e-4
            for run in wall_runs
        )
        for portal in layout.portals
    }
    route_opening_checks = {}
    for portal in layout.portals:
        shared = room_polygons[portal.room_a_id].boundary.intersection(
            room_polygons[portal.room_b_id].boundary
        )
        crossing = route.intersection(shared)
        opening = LineString(portal.opening_segment_xy_m)
        route_opening_checks[portal.portal_id] = not crossing.is_empty and opening.buffer(
            1.0e-6,
            cap_style=2,
        ).covers(crossing)
    door_sweep_checks: dict[str, bool] = {}
    door_leaf_checks: dict[str, bool] = {}
    for portal in layout.portals:
        if portal.kind != "door":
            continue
        sweep = Polygon(portal.swing_polygon_xy_m)
        door_sweep_checks[portal.portal_id] = all(
            sweep.intersection(footprint).area <= 1.0e-6 for footprint in root_footprints.values()
        )
        swing_room = room_polygons[portal.swing_room_id or ""]
        leaf = door_leaf_polygon(portal, swing_room)
        door_leaf_checks[portal.portal_id] = route.intersection(leaf).area <= 1.0e-6

    route_chain_valid = len(layout.route_portal_ids) == len(layout.route_room_ids) - 1
    if route_chain_valid:
        portal_by_id = {portal.portal_id: portal for portal in layout.portals}
        route_chain_valid = all(
            portal_id in portal_by_id
            and {
                portal_by_id[portal_id].room_a_id,
                portal_by_id[portal_id].room_b_id,
            }
            == {layout.route_room_ids[index], layout.route_room_ids[index + 1]}
            for index, portal_id in enumerate(layout.route_portal_ids)
        )
    checks = {
        "room_count_at_least_two": len(layout.rooms) >= 2,
        "room_graph_connected": visited == set(adjacency),
        "room_interiors_do_not_overlap": all(
            first.intersection(second).area <= 1.0e-6
            for index, first in enumerate(room_polygons.values())
            for second in list(room_polygons.values())[index + 1 :]
        ),
        "all_portals_on_shared_boundaries": all(portal_checks.values()),
        "all_portals_clear_route_width": all(
            portal.clear_width_m + 1.0e-6 >= layout.route_width_m for portal in layout.portals
        ),
        "route_is_single_connected_polygon": (
            isinstance(route, Polygon) and route.is_valid and not route.is_empty
        ),
        "route_stays_inside_building": building.buffer(1.0e-6).covers(route),
        "route_covers_robot_start": route.covers(Point(layout.robot_start_xy_m)),
        "route_portal_chain_complete": route_chain_valid,
        "route_crosses_shared_walls_only_at_portals": all(route_opening_checks.values()),
        "route_clears_root_furniture": all(
            route.intersection(footprint).area <= 1.0e-6 for footprint in root_footprints.values()
        ),
        "root_furniture_non_overlapping": furniture_non_overlap,
        "door_sweeps_clear_root_furniture": all(door_sweep_checks.values()),
        "open_door_leaves_clear_route": all(door_leaf_checks.values()),
        "internal_wall_openings_emitted": bool(wall_runs) and all(opening_checks.values()),
    }
    return {
        "schema_version": "1.0",
        "validator": "multi_room_metric_v3_hard_checks",
        "passed": all(checks.values()),
        "checks": checks,
        "room_count": len(layout.rooms),
        "portal_count": len(layout.portals),
        "route_room_ids": layout.route_room_ids,
        "route_portal_ids": layout.route_portal_ids,
        "adjacency": {key: sorted(value) for key, value in sorted(adjacency.items())},
        "portal_checks": portal_checks,
        "opening_checks": opening_checks,
        "route_opening_checks": route_opening_checks,
        "door_sweep_checks": door_sweep_checks,
        "door_leaf_checks": door_leaf_checks,
        "wall_run_count": len(wall_runs),
    }


class RoomProgram(_StrictModel):
    room_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    room_type: str = Field(min_length=1)
    dimensions_m: tuple[float, float, float]

    @model_validator(mode="after")
    def validate_dimensions(self) -> RoomProgram:
        if any(not math.isfinite(value) or value <= 0 for value in self.dimensions_m):
            raise ValueError(f"room program {self.room_id} dimensions must be positive")
        return self


RoomSide = Literal["east", "north", "west", "south"]


class RoomConnectionProgram(_StrictModel):
    portal_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    room_a_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    room_b_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    kind: Literal["door", "open_passage"] = "door"
    clear_width_m: float = Field(default=1.10, ge=0.80)
    clear_height_m: float = Field(default=2.10, gt=0.0)
    preferred_side_of_room_a: RoomSide | None = None
    hinge_side: Literal["left", "right"] = "left"
    swing_room_id: str | None = None
    initial_open_fraction: float = Field(default=1.0, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_rooms(self) -> RoomConnectionProgram:
        if self.room_a_id == self.room_b_id:
            raise ValueError("room connection requires two different rooms")
        if self.swing_room_id and self.swing_room_id not in {
            self.room_a_id,
            self.room_b_id,
        }:
            raise ValueError("room connection swing_room_id must be an endpoint")
        return self


class MultiRoomEntityRequest(_StrictModel):
    entity_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    room_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    center_uv: Point2
    footprint_m: Point2
    yaw_deg: float = 0.0
    parent_entity_id: str | None = None
    mount: str = "FLOOR"
    base_elevation_m: float = Field(default=0.0, ge=0.0)
    dimensions_m: tuple[float, float, float] | None = None
    category: str | None = None
    display_name: str | None = None

    @model_validator(mode="after")
    def validate_placement(self) -> MultiRoomEntityRequest:
        if any(value < 0.0 or value > 1.0 for value in self.center_uv):
            raise ValueError(f"entity {self.entity_id} center_uv must stay in [0, 1]")
        if any(not math.isfinite(value) or value <= 0 for value in self.footprint_m):
            raise ValueError(f"entity {self.entity_id} footprint must be positive")
        return self


class MultiRoomGenerationRequest(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    request_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    rooms: list[RoomProgram] = Field(min_length=2)
    connections: list[RoomConnectionProgram] = Field(min_length=1)
    route_room_ids: list[str] = Field(min_length=2)
    entities: list[MultiRoomEntityRequest] = Field(min_length=1)
    robot_start_uv: Point2 = (0.5, 0.5)
    route_width_m: float = Field(default=0.85, ge=0.75)
    robot_id: str | None = None
    robot_constraints_enabled: bool = True
    wall_thickness_m: float = Field(default=0.10, gt=0.0, le=0.30)
    seed: int = 0

    @model_validator(mode="after")
    def validate_program(self) -> MultiRoomGenerationRequest:
        from packages.robots.task_constraints import get_task_constraints
        if self.robot_constraints_enabled:
            object.__setattr__(self, "route_width_m", max(
                self.route_width_m, get_task_constraints(self.robot_id)["carry_corridor_width_m"]))
        room_ids = [room.room_id for room in self.rooms]
        if len(room_ids) != len(set(room_ids)):
            raise ValueError("room program IDs must be unique")
        known = set(room_ids)
        if len(self.connections) != len(self.rooms) - 1:
            raise ValueError("automatic multi-room packing requires a tree topology")
        portal_ids = [item.portal_id for item in self.connections]
        if len(portal_ids) != len(set(portal_ids)):
            raise ValueError("room connection portal IDs must be unique")
        edge_pairs = [
            frozenset((connection.room_a_id, connection.room_b_id))
            for connection in self.connections
        ]
        if len(edge_pairs) != len(set(edge_pairs)):
            raise ValueError("room connection endpoint pairs must be unique")
        adjacency: dict[str, set[str]] = {room_id: set() for room_id in room_ids}
        for connection in self.connections:
            if unknown := {connection.room_a_id, connection.room_b_id} - known:
                raise ValueError(f"room connection references unknown rooms: {sorted(unknown)}")
            if connection.clear_width_m + 1.0e-6 < self.route_width_m:
                raise ValueError(f"portal {connection.portal_id} is narrower than route_width_m")
            adjacency[connection.room_a_id].add(connection.room_b_id)
            adjacency[connection.room_b_id].add(connection.room_a_id)
        visited: set[str] = set()
        pending = [room_ids[0]]
        while pending:
            room_id = pending.pop()
            if room_id in visited:
                continue
            visited.add(room_id)
            pending.extend(adjacency[room_id] - visited)
        if visited != known:
            raise ValueError(f"room connection graph is disconnected: {sorted(known - visited)}")
        if unknown := set(self.route_room_ids) - known:
            raise ValueError(f"route program references unknown rooms: {sorted(unknown)}")
        if len(self.route_room_ids) != len(set(self.route_room_ids)):
            raise ValueError("automatic route_room_ids must form a simple room path")
        for room_a, room_b in zip(
            self.route_room_ids,
            self.route_room_ids[1:],
            strict=False,
        ):
            if frozenset((room_a, room_b)) not in edge_pairs:
                raise ValueError(f"route rooms are not adjacent: {room_a}, {room_b}")
        entity_ids = [entity.entity_id for entity in self.entities]
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError("multi-room entity request IDs must be unique")
        if unknown := {entity.room_id for entity in self.entities} - known:
            raise ValueError(f"entity requests reference unknown rooms: {sorted(unknown)}")
        if any(value < 0.0 or value > 1.0 for value in self.robot_start_uv):
            raise ValueError("robot_start_uv must stay in [0, 1]")
        return self


_SIDES: tuple[RoomSide, ...] = ("east", "north", "west", "south")
_OPPOSITE: dict[RoomSide, RoomSide] = {
    "east": "west",
    "west": "east",
    "north": "south",
    "south": "north",
}


def _attached_box(
    anchor: Polygon,
    dimensions: tuple[float, float, float],
    side: RoomSide,
) -> Polygon:
    minimum_x, minimum_y, maximum_x, maximum_y = anchor.bounds
    width, depth, _height = dimensions
    center_x = (minimum_x + maximum_x) / 2.0
    center_y = (minimum_y + maximum_y) / 2.0
    if side == "east":
        return box(maximum_x, center_y - depth / 2.0, maximum_x + width, center_y + depth / 2.0)
    if side == "west":
        return box(minimum_x - width, center_y - depth / 2.0, minimum_x, center_y + depth / 2.0)
    if side == "north":
        return box(center_x - width / 2.0, maximum_y, center_x + width / 2.0, maximum_y + depth)
    if side == "south":
        return box(center_x - width / 2.0, minimum_y - depth, center_x + width / 2.0, minimum_y)
    raise ValueError(f"unknown attachment side: {side}")


def _longest_shared_boundary(first: Polygon, second: Polygon) -> LineString:
    parts = _line_parts(first.boundary.intersection(second.boundary))
    if not parts:
        raise ValueError("attached rooms have no shared boundary")
    return max(parts, key=lambda item: item.length)


def _centered_subsegment(line: LineString, width_m: float) -> tuple[Point2, Point2]:
    if line.length < width_m + 0.10:
        raise ValueError("shared room boundary is too short for portal clearance")
    midpoint = line.length / 2.0
    start = line.interpolate(midpoint - width_m / 2.0)
    end = line.interpolate(midpoint + width_m / 2.0)
    return ((float(start.x), float(start.y)), (float(end.x), float(end.y)))


def generate_multi_room_layout(
    request: MultiRoomGenerationRequest,
) -> MultiRoomMetricLayoutSpec:
    programs = {room.room_id: room for room in request.rooms}
    start_room_id = request.route_room_ids[0]
    start_program = programs[start_room_id]
    width, depth, _height = start_program.dimensions_m
    placed: dict[str, Polygon] = {
        start_room_id: box(-width / 2.0, -depth / 2.0, width / 2.0, depth / 2.0)
    }
    pending = list(request.connections)
    while pending:
        progressed = False
        for connection in list(pending):
            a_placed = connection.room_a_id in placed
            b_placed = connection.room_b_id in placed
            if a_placed == b_placed:
                continue
            anchor_id = connection.room_a_id if a_placed else connection.room_b_id
            new_id = connection.room_b_id if a_placed else connection.room_a_id
            preferred = connection.preferred_side_of_room_a
            if preferred and not a_placed:
                preferred = _OPPOSITE[preferred]
            rotation = (request.seed + len(placed) * 3) % len(_SIDES)
            fallback = [*_SIDES[rotation:], *_SIDES[:rotation]]
            sides = ([preferred] if preferred else []) + [
                side for side in fallback if side != preferred
            ]
            selected: Polygon | None = None
            for side in sides:
                candidate = _attached_box(
                    placed[anchor_id],
                    programs[new_id].dimensions_m,
                    side,
                )
                if any(candidate.intersection(other).area > 1.0e-6 for other in placed.values()):
                    continue
                unintended_touch = any(
                    other_id != anchor_id and candidate.boundary.intersection(other).length > 1.0e-6
                    for other_id, other in placed.items()
                )
                if unintended_touch:
                    continue
                shared = _longest_shared_boundary(placed[anchor_id], candidate)
                if shared.length < connection.clear_width_m + 0.10:
                    continue
                selected = candidate
                break
            if selected is None:
                raise ValueError(
                    f"could not place room {new_id} without overlap around {anchor_id}"
                )
            placed[new_id] = selected
            pending.remove(connection)
            progressed = True
        if not progressed:
            raise ValueError("room connection order cannot reach every room from route start")

    rooms = [
        MetricRoom(
            room_id=program.room_id,
            room_type=program.room_type,
            floor_polygon_xy_m=[
                (float(x), float(y)) for x, y in list(placed[program.room_id].exterior.coords)[:-1]
            ],
            height_m=program.dimensions_m[2],
        )
        for program in request.rooms
    ]
    portals: list[MetricPortal] = []
    for connection in request.connections:
        shared = _longest_shared_boundary(
            placed[connection.room_a_id],
            placed[connection.room_b_id],
        )
        opening = _centered_subsegment(shared, connection.clear_width_m)
        if connection.kind == "door":
            swing_room_id = connection.swing_room_id or connection.room_a_id
            sweep = door_swing_polygon(
                opening_segment_xy_m=opening,
                hinge_side=connection.hinge_side,
                open_angle_deg=90.0,
                swing_room=placed[swing_room_id],
                portal_id=connection.portal_id,
            )
            portals.append(
                MetricPortal(
                    portal_id=connection.portal_id,
                    kind="door",
                    room_a_id=connection.room_a_id,
                    room_b_id=connection.room_b_id,
                    opening_segment_xy_m=opening,
                    clear_width_m=connection.clear_width_m,
                    clear_height_m=connection.clear_height_m,
                    wall_thickness_m=request.wall_thickness_m,
                    hinge_side=connection.hinge_side,
                    swing_room_id=swing_room_id,
                    swing_polygon_xy_m=sweep,
                    initial_open_fraction=connection.initial_open_fraction,
                )
            )
        else:
            portals.append(
                MetricPortal(
                    portal_id=connection.portal_id,
                    kind="open_passage",
                    room_a_id=connection.room_a_id,
                    room_b_id=connection.room_b_id,
                    opening_segment_xy_m=opening,
                    clear_width_m=connection.clear_width_m,
                    clear_height_m=connection.clear_height_m,
                    wall_thickness_m=request.wall_thickness_m,
                    hinge_side=None,
                    swing_room_id=None,
                    swing_polygon_xy_m=[],
                )
            )

    zones: list[MultiRoomMetricZone] = []
    for room in rooms:
        inset = placed[room.room_id].buffer(
            -(request.wall_thickness_m + 0.05),
            join_style="mitre",
        )
        if not isinstance(inset, Polygon) or inset.is_empty:
            raise ValueError(f"room {room.room_id} is too small for an interior zone")
        zones.append(
            MultiRoomMetricZone(
                zone_id=f"{room.room_id}_main",
                room_id=room.room_id,
                polygon_xy_m=[(float(x), float(y)) for x, y in list(inset.exterior.coords)[:-1]],
            )
        )
    zone_by_room = {zone.room_id: zone for zone in zones}
    entities: list[MetricEntityLayout] = []
    for entity in request.entities:
        zone = zone_by_room[entity.room_id]
        zone_polygon = Polygon(zone.polygon_xy_m)
        minimum_x, minimum_y, maximum_x, maximum_y = zone_polygon.bounds
        center = (
            minimum_x + entity.center_uv[0] * (maximum_x - minimum_x),
            minimum_y + entity.center_uv[1] * (maximum_y - minimum_y),
        )
        entities.append(
            MetricEntityLayout(
                entity_id=entity.entity_id,
                room_id=entity.room_id,
                center_xy_m=center,
                yaw_deg=entity.yaw_deg,
                footprint_m=entity.footprint_m,
                zone_id=zone.zone_id,
                zone_polygon_xy_m=zone.polygon_xy_m,
                parent_entity_id=entity.parent_entity_id,
                mount=entity.mount,
                base_elevation_m=entity.base_elevation_m,
                dimensions_m=entity.dimensions_m,
                category=entity.category,
                display_name=entity.display_name,
            )
        )

    portal_by_rooms = {
        frozenset((portal.room_a_id, portal.room_b_id)): portal for portal in portals
    }
    route_portals = [
        portal_by_rooms[frozenset((room_a, room_b))]
        for room_a, room_b in zip(
            request.route_room_ids,
            request.route_room_ids[1:],
            strict=False,
        )
    ]
    waypoints: list[Point2] = []
    for index, room_id in enumerate(request.route_room_ids):
        centroid = placed[room_id].centroid
        waypoints.append((float(centroid.x), float(centroid.y)))
        if index < len(route_portals):
            middle = portal_midpoint(route_portals[index])
            waypoints.append((float(middle.x), float(middle.y)))
    route_geometry = (
        LineString(waypoints)
        .buffer(
            request.route_width_m / 2.0,
            cap_style=2,
            join_style=2,
        )
        .intersection(unary_union(list(placed.values())).buffer(1.0e-8))
    )
    route_parts = _polygon_parts(route_geometry)
    if len(route_parts) != 1:
        raise ValueError("generated cross-room route is not one connected polygon")
    route_polygon = route_parts[0]
    start_polygon = placed[start_room_id]
    min_x, min_y, max_x, max_y = start_polygon.bounds
    robot_start = (
        min_x + request.robot_start_uv[0] * (max_x - min_x),
        min_y + request.robot_start_uv[1] * (max_y - min_y),
    )
    request_hash = _canonical_sha256(request.model_dump(mode="json"))
    layout = MultiRoomMetricLayoutSpec(
        source_blueprint=f"metric-v3:generated:{request.request_id}",
        source_blueprint_sha256=request_hash,
        source_hints_sha256=request_hash,
        rooms=rooms,
        portals=portals,
        zones=zones,
        entities=entities,
        route_width_m=request.route_width_m,
        robot_id=request.robot_id,
        robot_constraints_enabled=request.robot_constraints_enabled,
        route_polygon_xy_m=[
            (float(x), float(y)) for x, y in list(route_polygon.exterior.coords)[:-1]
        ],
        route_room_ids=request.route_room_ids,
        route_portal_ids=[portal.portal_id for portal in route_portals],
        robot_start_xy_m=robot_start,
        robot_start_room_id=start_room_id,
        wall_thickness_m=request.wall_thickness_m,
    )
    truth = _canonical_sha256(layout.model_dump(mode="json", exclude={"layout_truth_sha256"}))
    return layout.model_copy(update={"layout_truth_sha256": truth})


__all__ = [
    "MetricPortal",
    "MetricRoom",
    "MultiRoomEntityRequest",
    "MultiRoomGenerationRequest",
    "MultiRoomMetricLayoutSpec",
    "MultiRoomMetricZone",
    "RoomConnectionProgram",
    "RoomProgram",
    "WallRun",
    "build_multi_room_validation_report",
    "door_leaf_polygon",
    "door_swing_polygon",
    "generate_multi_room_layout",
    "multi_room_wall_runs",
    "portal_midpoint",
]
