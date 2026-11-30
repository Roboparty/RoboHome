"""Generation-time support/placement/service constraints using descriptor polygons only."""

from __future__ import annotations

import math
from typing import Any

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon

from packages.robots.task_constraints import depth_limits


def constrain_candidate_buckets(buckets: dict, config: dict) -> dict:
    """Prune impossible assets before selection, keeping original ranking intact."""
    from packages.robots.task_constraints import get_task_constraints

    if not config or not config.get("robot_constraints_enabled", True):
        return buckets
    profile = get_task_constraints(config.get("robot_id"))
    result = {role: list(items) for role, items in buckets.items()}
    object_id = config["movable_object_entity_id"]
    result[object_id] = [
        d for d in result[object_id] if min(d.native_bbox_m) <= profile["max_grip_dimension_m"]
    ]
    low, high = profile["support_height_range_m"]
    for role in (config["source_support_entity_id"], config["target_support_entity_id"]):
        result[role] = [d for d in result[role] if low <= d.height_m <= high]
    return result


class RobotConstraintError(ValueError):
    def __init__(self, check_id: str, **details: Any):
        self.robot_constraints = {"status": "failed", "check_id": check_id, **details}
        import json

        super().__init__(json.dumps({"robot_constraints": self.robot_constraints}))


def service_frame(
    entity: Any,
    descriptor: Any,
    floor: Polygon | None = None,
    inferred_normal: tuple[float, float] | None = None,
) -> tuple[Point, tuple[float, float], str]:
    """Use authored descriptor direction before inferring an inward layout face.

    A descriptor's authored axis need not be a photometrically verified semantic
    certificate for these rough constraints. Unknown/default-only axes do not
    override a real against-wall layout inference.
    """
    surface = Polygon(entity.support_footprint_xy_m or entity.visual_footprint_xy_m)
    axes = {"+X": (1, 0), "-X": (-1, 0), "+Y": (0, 1), "-Y": (0, -1)}
    local = axes.get(descriptor.functional_front_axis)
    if local is None and descriptor.front_axis_source != "unknown":
        local = axes.get(descriptor.front_axis)
    if local is None:
        for clearance in descriptor.operational_clearance:
            c = Polygon(clearance.polygon_m).centroid
            if math.hypot(c.x, c.y) > 1e-6:
                local = (c.x / math.hypot(c.x, c.y), c.y / math.hypot(c.x, c.y))
                break
    if local is not None:
        angle = math.radians(entity.yaw_deg)
        front = (
            local[0] * math.cos(angle) - local[1] * math.sin(angle),
            local[0] * math.sin(angle) + local[1] * math.cos(angle),
        )
        source = "descriptor"
    elif entity.world_front_vector_xy is not None:
        front = entity.world_front_vector_xy
        source = "descriptor"
    elif inferred_normal is not None:
        front, source = inferred_normal, "inferred"
    elif floor is not None:
        footprint = Polygon(entity.collision_footprint_xy_m or entity.visual_footprint_xy_m)
        # The closest room wall is the back wall for an against-wall placement.
        # Its inward normal is the operational front; no authored default +Y is used.
        walls = list(floor.exterior.coords)
        candidates = []
        for start, end in zip(walls, walls[1:], strict=False):
            dx, dy = end[0] - start[0], end[1] - start[1]
            length = math.hypot(dx, dy)
            if length <= 1e-8:
                continue
            normal = (-dy / length, dx / length)
            midpoint = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
            if not floor.covers(
                Point(midpoint[0] + normal[0] * 0.001, midpoint[1] + normal[1] * 0.001)
            ):
                normal = (-normal[0], -normal[1])
            candidates.append((footprint.distance(LineString([start, end])), normal))
        candidates.sort(key=lambda item: item[0])
        if candidates and candidates[0][0] <= 0.35:
            front = candidates[0][1]
        else:
            center = floor.representative_point()
            dx, dy = center.x - surface.centroid.x, center.y - surface.centroid.y
            if abs(dx) + abs(dy) <= 1e-8:
                front = (0.0, 1.0)  # Candidate only: service width/connectivity must still pass.
            else:
                front = (
                    (math.copysign(1.0, dx), 0.0)
                    if abs(dx) > abs(dy)
                    else (0.0, math.copysign(1.0, dy))
                )
        source = "inferred"
    else:
        raise RobotConstraintError("service_front_undetermined", entity_id=entity.entity_id)
    extent = max(
        (x - surface.centroid.x) * front[0] + (y - surface.centroid.y) * front[1]
        for x, y in surface.exterior.coords
    )
    return (
        Point(surface.centroid.x + extent * front[0], surface.centroid.y + extent * front[1]),
        front,
        source,
    )


def footprint_at(entity: Any, xy: tuple[float, float]) -> Polygon:
    return affinity.translate(
        affinity.rotate(Polygon(entity.visual_footprint_local_m), entity.yaw_deg, origin=(0, 0)),
        xoff=xy[0],
        yoff=xy[1],
    )


def endpoint_candidates(
    spec: Any,
    descriptors: Any,
    support: Any,
    movable: Any,
    height: float,
    profile: dict,
    floor: Any,
    obstacles: Any,
    radius: float,
    inferred_normal: tuple[float, float] | None = None,
) -> list[dict]:
    low, high = profile["support_height_range_m"]
    if not low <= height <= high:
        raise RobotConstraintError(
            "support_height", entity_id=support.entity_id, measured_m=height, allowed_m=[low, high]
        )
    comfort, reachable = depth_limits(profile, height)
    edge, normal, front_source = service_frame(
        support, descriptors[support.asset_id], floor, inferred_normal
    )
    tangent = (-normal[1], normal[0])
    surface = Polygon(support.support_footprint_xy_m or support.visual_footprint_xy_m)
    width = profile["body_width_m"]
    depth = profile["body_depth_m"] + 0.04
    obstacle_front = max(
        (x - edge.x) * normal[0] + (y - edge.y) * normal[1]
        for x, y in support.collision_footprint_xy_m
    )
    # The navigation circle represents lateral carrying clearance, NOT body length.
    # Dock with the actual rectangular footprint; keep a separate circular predock.
    offset = depth / 2 + 0.01 + max(0.0, obstacle_front)
    navigation_offset = max(offset, radius + 0.03 + max(0.0, obstacle_front))
    standoff_extra = max(0.0, offset - profile["body_depth_m"] / 2 - 0.01)
    output = []
    # Sample from the service edge inward, never seed at the tabletop centroid.
    for i in range(1, math.ceil(reachable / 0.025) + 1):
        d = min(i * 0.025, reachable)
        if d + standoff_extra > reachable:
            continue
        for j in range(0, 31):
            lateral = 0 if j == 0 else ((j + 1) // 2) * 0.05 * (1 if j % 2 else -1)
            xy = (
                edge.x - normal[0] * d + tangent[0] * lateral,
                edge.y - normal[1] * d + tangent[1] * lateral,
            )
            shape = footprint_at(movable, xy)
            if not surface.buffer(-0.015).covers(shape):
                continue
            if any(
                e.parent_entity_id == support.entity_id
                and e.entity_id != movable.entity_id
                and shape.buffer(0.01).intersects(Polygon(e.visual_footprint_xy_m))
                for e in spec.entities
            ):
                continue
            # Reserve a rectangle of the full footprint, outside drawer/door sweeps.
            station = (
                edge.x + normal[0] * offset + tangent[0] * lateral,
                edge.y + normal[1] * offset + tangent[1] * lateral,
            )
            navigation_station = (
                edge.x + normal[0] * navigation_offset + tangent[0] * lateral,
                edge.y + normal[1] * navigation_offset + tangent[1] * lateral,
            )
            strip = Polygon(
                [
                    (
                        station[0] + normal[0] * a + tangent[0] * b,
                        station[1] + normal[1] * a + tangent[1] * b,
                    )
                    for a, b in (
                        (-depth / 2, -width / 2),
                        (-depth / 2, width / 2),
                        (depth / 2, width / 2),
                        (depth / 2, -width / 2),
                    )
                ]
            )
            # Sweep the entire carrying width through the straight docking motion.
            carry_width = profile["carry_corridor_width_m"] + 0.04

            def rect(center, carry_width=carry_width):
                return Polygon(
                    [
                        (
                            center[0] + normal[0] * a + tangent[0] * b,
                            center[1] + normal[1] * a + tangent[1] * b,
                        )
                        for a, b in (
                            (-depth / 2, -carry_width / 2),
                            (-depth / 2, carry_width / 2),
                            (depth / 2, carry_width / 2),
                            (depth / 2, -carry_width / 2),
                        )
                    ]
                )

            docking_sweep = rect(station).union(rect(navigation_station)).convex_hull
            if (
                not floor.covers(strip)
                or strip.intersects(obstacles)
                or not floor.covers(docking_sweep)
                or docking_sweep.intersects(obstacles)
            ):
                continue
            output.append(
                dict(
                    xy=xy,
                    station=station,
                    navigation_station=navigation_station,
                    service_front_source=front_source,
                    service_front_normal_xy=normal,
                    docking_sweep_xy_m=list(docking_sweep.exterior.coords),
                    depth_m=d,
                    comfort_m=comfort,
                    effective_depth_m=d + standoff_extra,
                    standoff_extra_m=standoff_extra,
                    reachable_m=reachable,
                    service_strip_xy_m=list(strip.exterior.coords),
                    inferred_front=front_source == "inferred",
                    support_height_m=height,
                )
            )
    output.sort(
        key=lambda c: (
            c["effective_depth_m"] > comfort,
            abs(c["depth_m"] - 0.15),
            math.dist(c["xy"], (edge.x, edge.y)),
        )
    )
    if front_source == "inferred" and inferred_normal is None:
        for alternative in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
            if math.dist(alternative, normal) < 1e-6:
                continue
            try:
                output.extend(
                    endpoint_candidates(
                        spec,
                        descriptors,
                        support,
                        movable,
                        height,
                        profile,
                        floor,
                        obstacles,
                        radius,
                        inferred_normal=alternative,
                    )
                )
            except RobotConstraintError:
                pass
    if not output:
        raise RobotConstraintError(
            "service_or_depth",
            entity_id=support.entity_id,
            reachable_m=reachable,
            body_width_m=width,
        )
    return output


def move_entity(entity: Any, xy: tuple[float, float]) -> None:
    dx, dy = xy[0] - entity.center_xy_m[0], xy[1] - entity.center_xy_m[1]
    for field in (
        "visual_footprint_xy_m",
        "collision_footprint_xy_m",
        "support_footprint_xy_m",
        "layout_reserve_envelope_xy_m",
        "operational_clearance_polygon_xy_m",
    ):
        points = getattr(entity, field)
        if points:
            setattr(entity, field, [(x + dx, y + dy) for x, y in points])
    if entity.rotated_obb_m:
        obb = dict(entity.rotated_obb_m)
        if obb.get("center_m"):
            x, y, z = obb["center_m"]
            obb["center_m"] = [x + dx, y + dy, z]
        if obb.get("footprint_polygon_xy_m"):
            obb["footprint_polygon_xy_m"] = [
                (x + dx, y + dy) for x, y in obb["footprint_polygon_xy_m"]
            ]
        entity.rotated_obb_m = obb
    entity.center_xy_m = xy


def target_surroundings(
    spec: Any,
    descriptors: Any,
    target: Any,
    height: float,
    xy: tuple[float, float],
    movable: Any,
    hand_reserve_m: float = 0.0,
) -> dict:
    surface = Polygon(target.support_footprint_xy_m or target.visual_footprint_xy_m)
    bounds = surface.minimum_rotated_rectangle.exterior.coords
    sides = [LineString([bounds[i], bounds[i + 1]]) for i in range(4)]
    blockers = [
        e
        for e in spec.entities
        if e.entity_id not in (target.entity_id, movable.entity_id)
        and e.parent_entity_id is None
        and e.support_type == "floor"
        and e.base_elevation_m + descriptors[e.asset_id].height_m > height
    ]
    crowded = sum(
        any(side.distance(Polygon(e.visual_footprint_xy_m)) < 0.5 for e in blockers)
        for side in sides
    )
    # Conservative scalar hand reserve: same grip axis at source and destination.
    clearance = min(
        (
            footprint_at(movable, xy)
            .buffer(hand_reserve_m)
            .distance(Polygon(e.visual_footprint_xy_m))
            for e in blockers
        ),
        default=100.0,
    )
    return {
        "small_surface": min(s.length for s in sides) < 0.5,
        "crowded_sides": crowded,
        "hand_object_clearance_m": clearance,
        "hard": min(s.length for s in sides) < 0.5 and crowded >= 2,
    }
