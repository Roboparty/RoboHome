from __future__ import annotations

import heapq
import math
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from shapely.prepared import prep

from packages.asset_registry.descriptors import AssetDescriptor
from packages.scene_generation.metric_layout import MetricEntityLayout, MetricLayoutSpec


Point2 = tuple[float, float]
Point3 = tuple[float, float, float]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RobotPose(_StrictModel):
    x_m: float
    y_m: float
    yaw_deg: float


class ManipulationEndpoint(_StrictModel):
    entity_id: str
    support_entity_id: str
    position_xyz_m: Point3
    approach_pose: RobotPose
    navigation_pose: RobotPose | None = None


class PickMovePlaceTask(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    task_id: str
    task_type: Literal["pick_move_place"] = "pick_move_place"
    description_zh: str
    description_en: str
    movable_object_entity_id: str
    source_support_entity_id: str
    target_support_entity_id: str
    robot_start_pose: RobotPose
    pick: ManipulationEndpoint
    place: ManipulationEndpoint
    route_waypoints_xy_m: list[Point2] = Field(min_length=3)
    route_length_m: float = Field(gt=0)
    service_connectors_xy_m: dict[str, list[Point2]] = Field(default_factory=dict)
    robot_radius_m: float = Field(gt=0)
    planning_grid_m: float = Field(gt=0)
    required_portal_ids: list[str] = Field(default_factory=list)
    portal_waypoints_xy_m: list[Point2] = Field(default_factory=list)
    validation_checks: list[dict[str, Any]]
    passed: bool
    robot_constraints: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_task(self) -> PickMovePlaceTask:
        if self.pick.entity_id != self.movable_object_entity_id:
            raise ValueError("pick endpoint does not identify the movable object")
        if self.pick.support_entity_id != self.source_support_entity_id:
            raise ValueError("pick endpoint source support mismatch")
        if self.place.support_entity_id != self.target_support_entity_id:
            raise ValueError("place endpoint target support mismatch")
        if self.passed != all(bool(item.get("passed")) for item in self.validation_checks):
            raise ValueError("task pass flag disagrees with validation checks")
        return self


def _angle_toward(source: Point2, target: Point2) -> float:
    return ((math.degrees(math.atan2(target[1] - source[1], target[0] - source[0])) + 180) % 360) - 180


def _base_heights(
    spec: MetricLayoutSpec,
    descriptors: dict[str, AssetDescriptor],
) -> dict[str, float]:
    by_id = spec.entity_by_id
    output: dict[str, float] = {}
    unresolved = set(by_id)
    while unresolved:
        progressed = False
        for entity_id in sorted(unresolved):
            entity = by_id[entity_id]
            if entity.parent_entity_id and entity.parent_entity_id not in output:
                continue
            descriptor = descriptors[entity.asset_id or ""]
            if entity.parent_entity_id:
                parent = by_id[entity.parent_entity_id]
                parent_descriptor = descriptors[parent.asset_id or ""]
                output[entity_id] = output[parent.entity_id] + parent_descriptor.height_m
            elif entity.support_type == "wall":
                output[entity_id] = max(
                    0.85, (spec.room_dimensions_m[2] - descriptor.height_m) / 2.0
                )
            elif entity.support_type == "ceiling":
                output[entity_id] = max(0.0, spec.room_dimensions_m[2] - descriptor.height_m)
            else:
                output[entity_id] = 0.0
            unresolved.remove(entity_id)
            progressed = True
        if not progressed:
            raise ValueError(f"cannot resolve task support heights: {sorted(unresolved)}")
    return output


def _grid_key(point: Point2, step: float) -> tuple[int, int]:
    return round(point[0] / step), round(point[1] / step)


def _grid_point(key: tuple[int, int], step: float) -> Point2:
    return key[0] * step, key[1] * step


def _nearest_free_key(
    point: Point2,
    *,
    step: float,
    is_free: Any,
) -> tuple[int, int]:
    origin = _grid_key(point, step)
    for radius in range(0, 8):
        candidates = [
            (origin[0] + dx, origin[1] + dy)
            for dx in range(-radius, radius + 1)
            for dy in range(-radius, radius + 1)
            if max(abs(dx), abs(dy)) == radius
        ]
        candidates.sort(key=lambda key: math.dist(point, _grid_point(key, step)))
        for key in candidates:
            if is_free(_grid_point(key, step)):
                return key
    raise ValueError(f"no free planning grid cell near {point}")


def _astar(
    start: Point2,
    goal: Point2,
    *,
    step: float,
    is_free: Any,
) -> list[Point2] | None:
    start_key = _nearest_free_key(start, step=step, is_free=is_free)
    goal_key = _nearest_free_key(goal, step=step, is_free=is_free)
    queue: list[tuple[float, float, tuple[int, int]]] = [(0.0, 0.0, start_key)]
    parents: dict[tuple[int, int], tuple[int, int]] = {}
    costs = {start_key: 0.0}
    moves = [
        (-1, 0, 1.0),
        (1, 0, 1.0),
        (0, -1, 1.0),
        (0, 1, 1.0),
        (-1, -1, math.sqrt(2.0)),
        (-1, 1, math.sqrt(2.0)),
        (1, -1, math.sqrt(2.0)),
        (1, 1, math.sqrt(2.0)),
    ]
    visited: set[tuple[int, int]] = set()
    while queue:
        _, cost, current = heapq.heappop(queue)
        if current in visited:
            continue
        visited.add(current)
        if current == goal_key:
            chain = [current]
            while chain[-1] != start_key:
                chain.append(parents[chain[-1]])
            chain.reverse()
            points = [_grid_point(key, step) for key in chain]
            points[0] = start
            points[-1] = goal
            return points
        for dx, dy, weight in moves:
            neighbor = current[0] + dx, current[1] + dy
            point = _grid_point(neighbor, step)
            if not is_free(point):
                continue
            if dx and dy:
                if not is_free(_grid_point((current[0] + dx, current[1]), step)):
                    continue
                if not is_free(_grid_point((current[0], current[1] + dy), step)):
                    continue
            new_cost = cost + weight * step
            if new_cost >= costs.get(neighbor, float("inf")):
                continue
            costs[neighbor] = new_cost
            parents[neighbor] = current
            heuristic = math.dist(point, _grid_point(goal_key, step))
            heapq.heappush(queue, (new_cost + heuristic, new_cost, neighbor))
    return None


def _simplify(points: list[Point2]) -> list[Point2]:
    if len(points) <= 2:
        return points
    output = [points[0]]
    previous_direction: tuple[int, int] | None = None
    for index in range(1, len(points)):
        delta = (
            round((points[index][0] - points[index - 1][0]) * 1000),
            round((points[index][1] - points[index - 1][1]) * 1000),
        )
        gcd = math.gcd(abs(delta[0]), abs(delta[1])) or 1
        direction = delta[0] // gcd, delta[1] // gcd
        if previous_direction is not None and direction != previous_direction:
            output.append(points[index - 1])
        previous_direction = direction
    output.append(points[-1])
    return output


def _approach_candidates(
    entity: MetricEntityLayout,
    *,
    robot_radius: float,
    is_free: Any,
) -> list[Point2]:
    shape = Polygon(entity.collision_footprint_xy_m)
    boundary = shape.buffer(robot_radius + 0.24, join_style="round").exterior
    candidates = [
        (float(boundary.interpolate(index / 48.0, normalized=True).x),
         float(boundary.interpolate(index / 48.0, normalized=True).y))
        for index in range(48)
    ]
    candidates = [point for point in candidates if is_free(point)]
    candidates.sort(
        key=lambda point: (
            math.dist(point, entity.center_xy_m),
            round(math.atan2(point[1] - entity.center_xy_m[1], point[0] - entity.center_xy_m[0]), 6),
        )
    )
    return candidates


def build_pick_move_place_task(
    spec: MetricLayoutSpec,
    descriptors: dict[str, AssetDescriptor],
    config: dict[str, Any],
) -> PickMovePlaceTask:
    by_id = spec.entity_by_id
    object_id = str(config["movable_object_entity_id"])
    source_id = str(config["source_support_entity_id"])
    target_id = str(config["target_support_entity_id"])
    missing = {object_id, source_id, target_id} - set(by_id)
    if missing:
        raise ValueError(f"pick-move-place task references unknown entities: {sorted(missing)}")
    movable = by_id[object_id]
    source = by_id[source_id]
    target = by_id[target_id]
    if movable.parent_entity_id != source_id:
        raise ValueError(
            f"task object {object_id} is not initially supported by {source_id}: "
            f"parent={movable.parent_entity_id}"
        )
    if source_id == target_id:
        raise ValueError("pick and place supports must differ")
    from packages.robots.task_constraints import get_task_constraints
    from packages.scene_generation.robot_constraints import (
        RobotConstraintError, endpoint_candidates, move_entity, target_surroundings,
    )
    enabled = config.get("robot_constraints_enabled", True)
    profile = get_task_constraints(config.get("robot_id"))
    robot_radius = (profile["carry_corridor_width_m"] / 2 if enabled
                    else float(config.get("robot_radius_m", .28)))
    raw_room = Polygon(spec.room_polygon_xy_m)
    raw_shapes = [Polygon(e.collision_footprint_xy_m) for e in spec.entities
                  if e.parent_entity_id is None and e.support_type == "floor"]
    raw_shapes.extend(Polygon(points) for points in config.get("navigation_keepout_polygons_xy_m", []))
    # Descriptor clearance polygons are reserved sweep areas, not robot stand areas.
    for e in spec.entities:
        descriptor = descriptors[e.asset_id or ""]
        for clearance in descriptor.operational_clearance:
            if any(word in clearance.operation.lower() for word in ("door", "drawer", "open", "swing")):
                shape = affinity.rotate(Polygon(clearance.polygon_m), e.yaw_deg, origin=(0, 0))
                raw_shapes.append(affinity.translate(shape, xoff=e.center_xy_m[0], yoff=e.center_xy_m[1]))
    raw_obstacles = unary_union(raw_shapes)
    base = _base_heights(spec, descriptors)
    object_descriptor = descriptors[movable.asset_id or ""]
    grip_dimensions = movable.dimensions_m or object_descriptor.native_bbox_m
    grip_axis = min(range(3), key=lambda i: grip_dimensions[i])
    if enabled and grip_dimensions[grip_axis] > profile["max_grip_dimension_m"]:
        raise RobotConstraintError("grip_dimension", measured_m=grip_dimensions[grip_axis],
                                   maximum_m=profile["max_grip_dimension_m"])
    endpoint_data = {}
    grid = float(config.get("planning_grid_m", 0.10))
    room = Polygon(spec.room_polygon_xy_m).buffer(-robot_radius)
    obstacle_shapes = [
        Polygon(entity.collision_footprint_xy_m).buffer(robot_radius + 0.02)
        for entity in spec.entities
        if entity.parent_entity_id is None and entity.support_type == "floor"
    ]
    obstacle_shapes.extend(
        Polygon(points).buffer(robot_radius + 0.02, join_style="mitre")
        for points in config.get("navigation_keepout_polygons_xy_m", [])
    )
    obstacles = (raw_obstacles.buffer(robot_radius + .02) if enabled
                 else unary_union(obstacle_shapes))

    prepared_room = prep(room.buffer(1.0e-8))
    prepared_obstacles = prep(obstacles.buffer(1.0e-8))

    def is_free(point: Point2) -> bool:
        value = Point(point)
        return prepared_room.covers(value) and not prepared_obstacles.covers(value)

    start = tuple(float(value) for value in spec.robot_start_xy_m)
    pick_candidates = _approach_candidates(source, robot_radius=robot_radius, is_free=is_free)
    place_candidates = _approach_candidates(target, robot_radius=robot_radius, is_free=is_free)
    if not enabled and (not pick_candidates or not place_candidates):
        raise ValueError("task support has no collision-free robot approach pose")
    if enabled:
        for support in (source, target):
            height = base[support.entity_id] + descriptors[support.asset_id or ""].height_m
            endpoint_data[support.entity_id] = endpoint_candidates(
                spec, descriptors, support, movable, height, profile,
                raw_room, raw_obstacles, robot_radius)
        pick_candidates = [c["navigation_station"] for c in endpoint_data[source_id] if is_free(c["navigation_station"])]
        place_candidates = [c["navigation_station"] for c in endpoint_data[target_id] if is_free(c["navigation_station"])]
        # Retain sampling order: comfortable and shallow placements first.
    else:
        pick_candidates.sort(key=lambda point: math.dist(start, point))
    required_portals = list(config.get("required_portals") or [])
    portal_waypoints = [
        (
            (float(item["opening_segment_xy_m"][0][0]) + float(item["opening_segment_xy_m"][1][0])) / 2.0,
            (float(item["opening_segment_xy_m"][0][1]) + float(item["opening_segment_xy_m"][1][1])) / 2.0,
        )
        for item in required_portals
    ]
    selected: tuple[Point2, Point2, list[Point2], list[Point2]] | None = None
    best_length = float("inf")
    resampling_count = int(config.get("resampling_count", 0))
    selected_turn_diameter = 0.0
    selected_turn_point = None
    for pick_approach in list(dict.fromkeys(pick_candidates))[:32]:
        first = _astar(start, pick_approach, step=grid, is_free=is_free)
        if first is None:
            continue
        ordered_places = list(dict.fromkeys(place_candidates)) if enabled else sorted(
            place_candidates, key=lambda point: math.dist(pick_approach, point))
        for place_approach in ordered_places[:20]:
            segment_start = pick_approach
            second_segments: list[list[Point2]] = []
            for segment_goal in [*portal_waypoints, place_approach]:
                segment = _astar(segment_start, segment_goal, step=grid, is_free=is_free)
                if segment is None:
                    second_segments = []
                    break
                second_segments.append(segment)
                segment_start = segment_goal
            if not second_segments:
                continue
            second = []
            for segment in second_segments:
                simplified = _simplify(segment)
                second.extend(simplified if not second else simplified[1:])
            length = sum(math.dist(a, b) for a, b in zip(first, first[1:])) + sum(
                math.dist(a, b) for a, b in zip(second, second[1:])
            )
            turn_diameter = 0.0
            turn_point = None
            if enabled:
                # Check full continuous segments, including off-grid endpoint connectors.
                lines = [LineString(first), *[LineString(segment) for segment in second_segments]]
                if any(not raw_room.buffer(-robot_radius-.019).covers(line)
                       or line.distance(raw_obstacles) < robot_radius+.019 for line in lines):
                    resampling_count += 1
                    continue
                carry_line = LineString(second)
                for index in range(max(1, math.ceil(carry_line.length/grid))+1):
                    point = carry_line.interpolate(min(index*grid, carry_line.length))
                    diameter = 2*min(point.distance(raw_room.boundary), point.distance(raw_obstacles))
                    if diameter > turn_diameter:
                        turn_diameter, turn_point = diameter, (point.x, point.y)
                if turn_diameter + 1e-8 < profile["carry_turn_diameter_m"]:
                    resampling_count += 1
                    continue
            if length < best_length:
                best_length = length
                selected = pick_approach, place_approach, first, second
                selected_turn_diameter, selected_turn_point = turn_diameter, turn_point
        if selected is not None:
            break
    if selected is None:
        if enabled:
            raise RobotConstraintError("connected_carry_route_or_turn", profile_id=profile["profile_id"],
                                       resampling_count=resampling_count)
        raise ValueError("no connected robot path from start through pick to place")
    pick_approach, place_approach, first_path, second_path = selected
    route = _simplify(first_path) + second_path[1:]
    robot_summary = {"enabled": enabled, "profile": profile, "status": "disabled", "checks": [],
                     "resampling_count": resampling_count}
    if enabled:
        pick_data = next(c for c in endpoint_data[source_id] if c["navigation_station"] == pick_approach)
        place_data = next(c for c in endpoint_data[target_id] if c["navigation_station"] == place_approach)
        move_entity(movable, pick_data["xy"])
        config = {**config, "place_offset_xy_m": (
            place_data["xy"][0]-target.center_xy_m[0], place_data["xy"][1]-target.center_xy_m[1])}
        surroundings = target_surroundings(spec, descriptors, target, place_data["support_height_m"],
                                           place_data["xy"], movable, profile["max_grip_dimension_m"]/2)
        if surroundings["hand_object_clearance_m"] < .01:
            raise RobotConstraintError("target_hand_clearance", **surroundings)
        hard_reasons = []
        if any(c["effective_depth_m"] > c["comfort_m"] for c in (pick_data, place_data)):
            hard_reasons.append("outside_comfort_depth")
        if surroundings["hard"]:
            hard_reasons.append("small_crowded_target")
        if profile["profile_id"] in ("luna", "default_all") and .08 <= grip_dimensions[grip_axis] <= .099:
            hard_reasons.append("luna_gripper_withdrawal_margin")
        raised = profile["profile_id"] in ("g1", "default_all") and place_data["support_height_m"] > .52
        robot_summary.update(status="hard" if hard_reasons else "passed", difficulty="hard" if hard_reasons else "standard",
            hard_reasons=hard_reasons,
            service_front_source={"source": pick_data["service_front_source"], "target": place_data["service_front_source"]},
            checks=[
                {"check_id": "support_height", "passed": True,
                 "measured_m": [pick_data["support_height_m"], place_data["support_height_m"]]},
                {"check_id": "placement_depth", "passed": True, "source": pick_data, "target": place_data},
                {"check_id": "service_and_spawn_connected", "passed": True,
                 "body_width_m": profile["body_width_m"], "body_depth_m": profile["body_depth_m"],
                 "source_docking_sweep_xy_m": pick_data["docking_sweep_xy_m"],
                 "target_docking_sweep_xy_m": place_data["docking_sweep_xy_m"]},
                {"check_id": "carry_corridor", "passed": True,
                 "required_m": profile["carry_corridor_width_m"],
                 "docking_width_m": profile["carry_corridor_width_m"] + .04,
                 "scope": "circular transit plus full-width rectangular docking sweeps",
                 "measured_m": 2*min(LineString(second_path).distance(raw_obstacles),
                                      LineString(second_path).distance(raw_room.boundary))},
                {"check_id": "carry_turn", "passed": True, "measured_m": selected_turn_diameter,
                 "center_xy_m": selected_turn_point, "required_m": profile["carry_turn_diameter_m"]},
                {"check_id": "grip_dimension", "passed": True, "axis": grip_axis,
                 "measured_m": grip_dimensions[grip_axis], "required_max_m": profile["max_grip_dimension_m"]},
                {"check_id": "target_surroundings", "passed": True, **surroundings},
                {"check_id": "g1_raise_before_approach", "passed": True, "required": raised},
            ])
    base = _base_heights(spec, descriptors)
    movable_descriptor = descriptors[movable.asset_id or ""]
    target_descriptor = descriptors[target.asset_id or ""]
    pick_position = (
        float(movable.center_xy_m[0]),
        float(movable.center_xy_m[1]),
        round(base[object_id] + movable_descriptor.height_m / 2.0, 6),
    )
    place_offset = tuple(float(value) for value in config.get("place_offset_xy_m", (0.0, 0.0)))
    place_position = (
        round(float(target.center_xy_m[0]) + place_offset[0], 6),
        round(float(target.center_xy_m[1]) + place_offset[1], 6),
        round(base[target_id] + target_descriptor.height_m + movable_descriptor.height_m / 2.0, 6),
    )
    place_shape = affinity.rotate(
        Polygon(movable.visual_footprint_local_m),
        movable.yaw_deg,
        origin=(0.0, 0.0),
    )
    place_shape = affinity.translate(
        place_shape,
        xoff=place_position[0],
        yoff=place_position[1],
    )
    target_surface = Polygon(target.support_footprint_xy_m).buffer(-0.015)
    if target_surface.is_empty:
        target_surface = Polygon(target.visual_footprint_xy_m).buffer(-0.015)
    place_supported = target_surface.buffer(1.0e-6).covers(place_shape)
    child_blockers = [
        child.entity_id
        for child in spec.entities
        if child.parent_entity_id == target_id
        and child.entity_id != object_id
        and place_shape.intersection(Polygon(child.visual_footprint_xy_m)).area > 1.0e-7
    ]
    maximum_height = profile["support_height_range_m"][1] if enabled else float(config.get("maximum_manipulation_height_m", 1.55))
    start_yaw = _angle_toward(start, route[1]) if len(route) > 1 else 0.0
    route_line = LineString(route)
    portal_checks = [
        {
            "check_id": f"route_crosses_portal_{item['portal_id']}",
            "passed": route_line.intersects(LineString(item["opening_segment_xy_m"])),
            "details": (
                f"portal={item['portal_id']} opening={item['opening_segment_xy_m']}"
            ),
        }
        for item in required_portals
    ]
    checks = [
        {"check_id": "task_object_on_declared_source", "passed": True,
         "details": f"{object_id}.parent={source_id}"},
        {"check_id": "robot_start_collision_free", "passed": is_free(start),
         "details": f"start={start}"},
        {"check_id": "pick_approach_collision_free", "passed": is_free(pick_approach),
         "details": f"pick_approach={pick_approach}"},
        {"check_id": "place_approach_collision_free", "passed": is_free(place_approach),
         "details": f"place_approach={place_approach}"},
        {"check_id": "start_pick_place_path_connected", "passed": len(route) >= 3,
         "details": f"waypoints={len(route)} length_m={best_length:.3f}"},
        {"check_id": "target_support_differs_from_source", "passed": source_id != target_id,
         "details": f"source={source_id} target={target_id}"},
        {"check_id": "place_footprint_supported", "passed": place_supported,
         "details": f"target={target_id} place_xy={place_position[:2]}"},
        {"check_id": "place_pose_clear_of_existing_children", "passed": not child_blockers,
         "details": f"blocking_children={child_blockers}"},
        {"check_id": "pick_and_place_height_reachable",
         "passed": (all(profile["support_height_range_m"][0] <= h <= maximum_height for h in (base[object_id], base[target_id]+target_descriptor.height_m)) if enabled else pick_position[2] <= maximum_height and place_position[2] <= maximum_height),
         "details": (
             f"pick_z={pick_position[2]:.3f} place_z={place_position[2]:.3f} "
             f"maximum_z={maximum_height:.3f}"
         )},
        *portal_checks,
    ]
    passed = all(bool(item["passed"]) for item in checks)
    if not passed:
        failures = [
            f"{item['check_id']}:{item['details']}" for item in checks if not item["passed"]
        ]
        raise ValueError("pick-move-place task hard checks failed: " + "; ".join(failures))
    if enabled:
        from packages.scene_generation.asset_first import _canonical_sha256
        spec.layout_truth_sha256 = _canonical_sha256({
            **spec.model_dump(mode="json"), "layout_truth_sha256": None})
    pick_service = pick_data["station"] if enabled else pick_approach
    place_service = place_data["station"] if enabled else place_approach
    service_connectors = {"pick": [pick_approach, pick_service],
                          "place": [place_approach, place_service]} if enabled else {}
    if enabled:
        best_length += 2*math.dist(pick_approach, pick_service) + math.dist(place_approach, place_service)
    return PickMovePlaceTask(
        task_id=str(config["task_id"]),
        description_zh=str(config["description_zh"]),
        description_en=str(config["description_en"]),
        movable_object_entity_id=object_id,
        source_support_entity_id=source_id,
        target_support_entity_id=target_id,
        robot_start_pose=RobotPose(x_m=start[0], y_m=start[1], yaw_deg=round(start_yaw, 6)),
        pick=ManipulationEndpoint(
            entity_id=object_id,
            support_entity_id=source_id,
            position_xyz_m=pick_position,
            approach_pose=RobotPose(
                x_m=round(pick_service[0], 6), y_m=round(pick_service[1], 6),
                yaw_deg=round(_angle_toward(pick_service, pick_position[:2] if enabled else source.center_xy_m), 6),
            ),
            navigation_pose=RobotPose(x_m=pick_approach[0], y_m=pick_approach[1],
                yaw_deg=round(_angle_toward(pick_approach, pick_position[:2]), 6)) if enabled else None,
        ),
        place=ManipulationEndpoint(
            entity_id=object_id,
            support_entity_id=target_id,
            position_xyz_m=place_position,
            approach_pose=RobotPose(
                x_m=round(place_service[0], 6), y_m=round(place_service[1], 6),
                yaw_deg=round(_angle_toward(place_service, place_position[:2] if enabled else target.center_xy_m), 6),
            ),
            navigation_pose=RobotPose(x_m=place_approach[0], y_m=place_approach[1],
                yaw_deg=round(_angle_toward(place_approach, place_position[:2]), 6)) if enabled else None,
        ),
        route_waypoints_xy_m=[(round(x, 6), round(y, 6)) for x, y in route],
        route_length_m=round(best_length, 6),
        service_connectors_xy_m=service_connectors,
        robot_radius_m=robot_radius,
        planning_grid_m=grid,
        required_portal_ids=[str(item["portal_id"]) for item in required_portals],
        portal_waypoints_xy_m=[
            (round(point[0], 6), round(point[1], 6)) for point in portal_waypoints
        ],
        validation_checks=checks,
        passed=passed,
        robot_constraints=robot_summary,
    )


def load_task(path: Path) -> PickMovePlaceTask:
    return PickMovePlaceTask.model_validate_json(path.read_text(encoding="utf-8"))
