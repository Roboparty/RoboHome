from __future__ import annotations

import hashlib
import json
import math
from typing import Literal

from shapely.geometry import LineString, Polygon

from packages.scene_generation.metric_layout import MetricLayoutSpec
from packages.scene_generation.multi_room import (
    MetricPortal,
    MetricRoom,
    MultiRoomMetricLayoutSpec,
    MultiRoomMetricZone,
    build_multi_room_validation_report,
    door_leaf_polygon,
    door_swing_polygon,
    multi_room_wall_runs,
)


def _canonical_sha256(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def derive_two_room_metric_v3(
    placement: MetricLayoutSpec,
    *,
    source_entity_id: str,
    target_entity_id: str,
    movable_entity_id: str,
    room_ids: tuple[str, str],
    room_types: tuple[str, str],
    split_axis: Literal["x", "y"],
    portal_id: str,
    seed: int,
) -> MultiRoomMetricLayoutSpec:
    """Promote a validated two-zone placement to authoritative Metric V3 topology."""

    width, depth, height = placement.room_dimensions_m
    room_a_id, room_b_id = room_ids
    if split_axis == "x":
        room_a_polygon = [
            (-width / 2.0, -depth / 2.0),
            (0.0, -depth / 2.0),
            (0.0, depth / 2.0),
            (-width / 2.0, depth / 2.0),
        ]
        room_b_polygon = [
            (0.0, -depth / 2.0),
            (width / 2.0, -depth / 2.0),
            (width / 2.0, depth / 2.0),
            (0.0, depth / 2.0),
        ]
        portal_width = min(max(placement.route_width_m + 0.20, 1.35), depth - 0.30)
        opening = ((0.0, -portal_width / 2.0), (0.0, portal_width / 2.0))
    else:
        room_a_polygon = [
            (-width / 2.0, -depth / 2.0),
            (width / 2.0, -depth / 2.0),
            (width / 2.0, 0.0),
            (-width / 2.0, 0.0),
        ]
        room_b_polygon = [
            (-width / 2.0, 0.0),
            (width / 2.0, 0.0),
            (width / 2.0, depth / 2.0),
            (-width / 2.0, depth / 2.0),
        ]
        portal_width = min(max(placement.route_width_m + 0.20, 1.35), width - 0.30)
        opening = ((-portal_width / 2.0, 0.0), (portal_width / 2.0, 0.0))

    rooms = [
        MetricRoom(
            room_id=room_a_id,
            room_type=room_types[0],
            floor_polygon_xy_m=room_a_polygon,
            height_m=height,
        ),
        MetricRoom(
            room_id=room_b_id,
            room_type=room_types[1],
            floor_polygon_xy_m=room_b_polygon,
            height_m=height,
        ),
    ]
    swing_polygon = door_swing_polygon(
        opening_segment_xy_m=opening,
        hinge_side="left" if seed % 2 == 0 else "right",
        open_angle_deg=90.0,
        swing_room=Polygon(room_a_polygon),
        portal_id=portal_id,
    )
    portal = MetricPortal(
        portal_id=portal_id,
        kind="door",
        room_a_id=room_a_id,
        room_b_id=room_b_id,
        opening_segment_xy_m=opening,
        clear_width_m=portal_width,
        clear_height_m=min(2.20, height - 0.20),
        wall_thickness_m=0.10,
        hinge_side="left" if seed % 2 == 0 else "right",
        swing_room_id=room_a_id,
        swing_polygon_xy_m=swing_polygon,
        initial_open_fraction=1.0,
    )
    zone_room = {"room_a_zone": room_a_id, "room_b_zone": room_b_id}
    zones = [
        MultiRoomMetricZone(
            zone_id=zone.zone_id,
            room_id=zone_room[zone.zone_id],
            polygon_xy_m=zone.polygon_xy_m,
        )
        for zone in placement.zones
        if zone.zone_id in zone_room
    ]
    entity_room = {
        source_entity_id: room_a_id,
        movable_entity_id: room_a_id,
        target_entity_id: room_b_id,
    }
    entities = []
    for entity in placement.entities:
        room_id = entity_room.get(entity.entity_id, zone_room.get(entity.zone_id))
        if room_id is None:
            raise ValueError(f"cannot assign room ownership to {entity.entity_id}")
        entities.append(entity.model_copy(update={"room_id": room_id}))

    draft = MultiRoomMetricLayoutSpec(
        source_blueprint=placement.source_blueprint,
        source_blueprint_sha256=placement.source_blueprint_sha256,
        source_hints_sha256=placement.source_hints_sha256,
        rooms=rooms,
        portals=[portal],
        zones=zones,
        entities=entities,
        keep_out_regions=[],
        route_width_m=placement.route_width_m,
        route_polygon_xy_m=placement.route_polygon_xy_m,
        route_room_ids=[room_a_id, room_b_id],
        route_portal_ids=[portal_id],
        robot_start_xy_m=placement.robot_start_xy_m,
        robot_start_room_id=room_a_id,
        wall_thickness_m=0.10,
        asset_binding_mode="asset_first",
        asset_descriptor_index=placement.asset_descriptor_index,
        asset_selection_path=placement.asset_selection_path,
        asset_selection_sha256=placement.asset_selection_sha256,
        coordinate_solver="metric_v3_two_room_from_seeded_asset_placement",
    )
    truth = _canonical_sha256(draft.model_dump(mode="json", exclude={"layout_truth_sha256"}))
    layout = draft.model_copy(update={"layout_truth_sha256": truth})
    report = build_multi_room_validation_report(layout)
    if not report["passed"]:
        failures = [key for key, passed in report["checks"].items() if not passed]
        raise ValueError(f"Metric V3 promotion failed: {failures}")
    return layout


def multi_room_render_payload(layout: MultiRoomMetricLayoutSpec) -> dict[str, object]:
    building_boundary = layout.building_polygon.boundary
    internal_runs = []
    for run in multi_room_wall_runs(layout):
        line = LineString((run.start_xy_m, run.end_xy_m))
        midpoint = line.interpolate(0.5, normalized=True)
        if building_boundary.distance(midpoint) <= 1.0e-5:
            continue
        internal_runs.append(
            {
                "start_xy_m": list(run.start_xy_m),
                "end_xy_m": list(run.end_xy_m),
                "floor_elevation_m": run.floor_elevation_m,
                "height_m": run.height_m,
            }
        )
    portals = []
    for portal in layout.portals:
        item = portal.model_dump(mode="json")
        if portal.kind == "door":
            swing_room = Polygon(
                layout.room_by_id[portal.swing_room_id or ""].floor_polygon_xy_m
            )
            leaf = door_leaf_polygon(portal, swing_room).minimum_rotated_rectangle
            points = list(leaf.exterior.coords)[:-1]
            edges = [
                (math.dist(points[index], points[(index + 1) % 4]), index)
                for index in range(4)
            ]
            _length, edge_index = max(edges)
            start = points[edge_index]
            end = points[(edge_index + 1) % 4]
            item["door_leaf_center_xy_m"] = [
                float(leaf.centroid.x),
                float(leaf.centroid.y),
            ]
            item["door_leaf_yaw_deg"] = math.degrees(
                math.atan2(end[1] - start[1], end[0] - start[0])
            )
        portals.append(item)
    return {
        "schema_version": "3.0",
        "rooms": [room.model_dump(mode="json") for room in layout.rooms],
        "portals": portals,
        "interior_wall_segments": internal_runs,
        "route_room_ids": layout.route_room_ids,
        "route_portal_ids": layout.route_portal_ids,
        "validation": build_multi_room_validation_report(layout),
    }
