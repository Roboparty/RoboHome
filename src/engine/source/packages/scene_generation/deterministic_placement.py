from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from shapely import affinity  # type: ignore[import-untyped]
from shapely.geometry import Polygon, box  # type: ignore[import-untyped]
from shapely.strtree import STRtree  # type: ignore[import-untyped]

from packages.core.files import atomic_write_text
from packages.scene_generation.agent_orchestration import DeterministicPlacementPolicy
from packages.scene_generation.dependency_graph import SceneDependencyGraph
from packages.scene_generation.metric_layout import (
    MetricLayoutSpec,
    MetricLayoutValidation,
    validate_metric_layout_footprints,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlacementMeasurement(_StrictModel):
    entity_id: str
    parent_id: str | None = None
    local_bbox_min_m: tuple[float, float, float]
    local_bbox_max_m: tuple[float, float, float]
    original_translation_m: tuple[float, float, float]
    corrected_translation_m: tuple[float, float, float]
    yaw_deg: float = 0.0
    target_center_xy_m: tuple[float, float] | None = None
    footprint_polygon_xy_m: list[tuple[float, float]] = Field(default_factory=list)
    world_bbox_min_m: tuple[float, float, float]
    world_bbox_max_m: tuple[float, float, float]
    room_boundary_margin_m: float
    floor_gap_m: float | None = None
    penetration_m: float = Field(default=0.0, ge=0)
    support_coverage: float | None = None
    com_margin_m: float | None = None
    task_support_surface_height_m: float | None = None
    collision_free: bool = True
    asset_sha256: str | None = None
    transform_sha256: str
    candidate_kind: str
    narrow_phase_backend: str
    hard_gates_passed: bool
    failures: list[str] = Field(default_factory=list)


class PlacementCertificate(_StrictModel):
    schema_version: str = "1.0"
    subtree_id: str
    solver: str = "deterministic_shapely_strtree"
    api_token_count: int = 0
    elapsed_s: float = Field(ge=0)
    hard_gates_passed: bool
    failures: list[str] = Field(default_factory=list)
    entities: list[PlacementMeasurement] = Field(default_factory=list)


class SemanticConstraintMeasurement(_StrictModel):
    constraint_id: str
    relation: str
    subject: str
    object: str
    anchor: str | None = None
    minimum_distance_m: float | None = Field(default=None, ge=0)
    maximum_distance_m: float | None = Field(default=None, ge=0)
    measured_distance_m: float | None = Field(default=None, ge=0)
    maximum_angle_degrees: float | None = Field(default=None, ge=0, le=180)
    measured_angle_degrees: float | None = Field(default=None, ge=0, le=180)
    forward_axis_local: str | None = None
    maximum_cosine: float | None = Field(default=None, ge=-1, le=1)
    measured_cosine: float | None = Field(default=None, ge=-1, le=1)
    hard_gates_passed: bool


class WorldGeometryCertificate(_StrictModel):
    schema_version: str = "1.0"
    solver: str = "deterministic_shapely_strtree"
    api_token_count: int = 0
    elapsed_s: float = Field(ge=0)
    hard_gates_passed: bool
    room_polygon_xy_m: list[tuple[float, float]]
    transform_sha256: str
    state_transform_sha256: str | None = None
    usd_transform_sha256: str | None = None
    usd_validation_passed: bool | None = None
    failures: list[str] = Field(default_factory=list)
    entities: list[PlacementMeasurement] = Field(default_factory=list)
    semantic_constraints: list[SemanticConstraintMeasurement] = Field(default_factory=list)
    parallel_intervals: list[dict[str, float | str]] = Field(default_factory=list)
    dropped_optional_entities: dict[str, str] = Field(default_factory=dict)
    metric_layout_spec_sha256: str | None = None
    metric_layout_validation: MetricLayoutValidation | None = None


@dataclass(frozen=True)
class _Geometry:
    entity_id: str
    minimum: tuple[float, float, float]
    maximum: tuple[float, float, float]
    original: tuple[float, float, float]
    yaw_degrees: float

    @property
    def footprint(self) -> Polygon:
        shape = box(self.minimum[0], self.minimum[1], self.maximum[0], self.maximum[1])
        if self.yaw_degrees:
            shape = affinity.rotate(shape, self.yaw_degrees, origin=(0.0, 0.0))
        return shape


@dataclass(frozen=True)
class PlacementSolution:
    translations: dict[str, tuple[float, float, float]]
    measurements: dict[str, PlacementMeasurement]
    world_certificate: WorldGeometryCertificate
    yaw_degrees: dict[str, float] = field(default_factory=dict)
    metric_layout_spec: MetricLayoutSpec | None = None
    parent_by_entity: dict[str, str | None] = field(default_factory=dict)


def _finite_vector(value: Any, *, name: str) -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name}:expected_xyz")
    result = tuple(float(item) for item in value)
    if not all(math.isfinite(item) and abs(item) < 1.0e20 for item in result):
        raise ValueError(f"{name}:non_finite")
    return result  # type: ignore[return-value]


def _yaw_degrees(rotation: Any) -> float:
    if not isinstance(rotation, (list, tuple)) or len(rotation) != 4:
        return 0.0
    w, x, y, z = (float(item) for item in rotation)
    return math.degrees(math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z)))


def _sha(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _room_polygon(evidence: dict[str, Any]) -> tuple[Polygon, float]:
    rooms = evidence.get("rooms") or {}
    if not isinstance(rooms, dict) or not rooms:
        raise ValueError("room_geometry:missing")
    room = next(iter(rooms.values()))
    if not isinstance(room, dict):
        raise ValueError("room_geometry:invalid")
    polygon_xy = room.get("floor_polygon_xy_m")
    if isinstance(polygon_xy, list) and len(polygon_xy) >= 3:
        polygon = Polygon(
            [
                (float(point[0]), float(point[1]))
                for point in polygon_xy
                if isinstance(point, (list, tuple)) and len(point) >= 2
            ]
        )
        if not polygon.is_valid or polygon.is_empty or polygon.area <= 0:
            raise ValueError("room_geometry:invalid_floor_polygon")
        floor_z = float(room.get("floor_z_m") or 0.0)
        return polygon, floor_z
    minimum = room.get("floor_bbox_min")
    maximum = room.get("floor_bbox_max")
    if minimum is not None and maximum is not None:
        low = _finite_vector(minimum, name="floor_bbox_min")
        high = _finite_vector(maximum, name="floor_bbox_max")
        if high[0] <= low[0] or high[1] <= low[1]:
            raise ValueError("room_geometry:empty_floor")
        return box(low[0], low[1], high[0], high[1]), high[2]
    length = float(room.get("length") or 0.0)
    width = float(room.get("width") or 0.0)
    if not math.isfinite(length) or not math.isfinite(width) or min(length, width) <= 0:
        raise ValueError("room_geometry:missing_floor_bounds")
    return box(-length / 2.0, -width / 2.0, length / 2.0, width / 2.0), 0.0


def _geometry(entity_id: str, record: dict[str, Any]) -> _Geometry:
    minimum = _finite_vector(record.get("bbox_min_local_m"), name=f"{entity_id}:bbox_min")
    maximum = _finite_vector(record.get("bbox_max_local_m"), name=f"{entity_id}:bbox_max")
    if any(maximum[index] <= minimum[index] for index in range(3)):
        raise ValueError(f"{entity_id}:empty_bbox")
    transform = record.get("transform") or {}
    original = _finite_vector(transform.get("translation", [0, 0, 0]), name=f"{entity_id}:pose")
    return _Geometry(
        entity_id=entity_id,
        minimum=minimum,
        maximum=maximum,
        original=original,
        yaw_degrees=_yaw_degrees(transform.get("rotation_wxyz")),
    )


def _parent_map(graph: SceneDependencyGraph) -> dict[str, str | None]:
    architecture = {node.node_id for node in graph.nodes if node.kind == "architecture"}
    result: dict[str, str | None] = {}
    for node in graph.nodes:
        if node.kind == "architecture" or node.execution == "external":
            continue
        semantic = [item for item in node.depends_on if item not in architecture]
        result[node.node_id] = semantic[0] if semantic else None
    return result


def _depth(entity_id: str, parents: dict[str, str | None]) -> int:
    seen: set[str] = set()
    current = entity_id
    result = 0
    while parents.get(current) is not None:
        if current in seen:
            raise ValueError(f"dependency_cycle:{entity_id}")
        seen.add(current)
        current = str(parents[current])
        result += 1
    return result


def _translated(shape: Polygon, pose: tuple[float, float, float]) -> Polygon:
    return affinity.translate(shape, xoff=pose[0], yoff=pose[1])


def _opposition_cosine(subject: Polygon, other: Polygon, anchor: Polygon) -> float:
    anchor_center = anchor.centroid
    subject_center = subject.centroid
    other_center = other.centroid
    left = (subject_center.x - anchor_center.x, subject_center.y - anchor_center.y)
    right = (other_center.x - anchor_center.x, other_center.y - anchor_center.y)
    denominator = math.hypot(*left) * math.hypot(*right)
    if denominator <= 1.0e-9:
        return 1.0
    return float((left[0] * right[0] + left[1] * right[1]) / denominator)


def _analytic_box_signed_distance(
    left: _Geometry,
    left_pose: tuple[float, float, float],
    right: _Geometry,
    right_pose: tuple[float, float, float],
) -> float:
    left_shape = _translated(left.footprint, left_pose)
    right_shape = _translated(right.footprint, right_pose)
    left_z = (left_pose[2] + left.minimum[2], left_pose[2] + left.maximum[2])
    right_z = (right_pose[2] + right.minimum[2], right_pose[2] + right.maximum[2])
    xy_distance = left_shape.distance(right_shape)
    z_distance = max(right_z[0] - left_z[1], left_z[0] - right_z[1], 0.0)
    if xy_distance > 0 or z_distance > 0:
        return math.hypot(xy_distance, z_distance)
    xy_penetration = math.sqrt(max(left_shape.intersection(right_shape).area, 0.0))
    z_penetration = min(left_z[1], right_z[1]) - max(left_z[0], right_z[0])
    return -min(xy_penetration, z_penetration)


def _drake_box_signed_distance(
    left: _Geometry,
    left_pose: tuple[float, float, float],
    right: _Geometry,
    right_pose: tuple[float, float, float],
) -> tuple[float, str]:
    try:
        from pydrake.geometry import (  # type: ignore[import-not-found]
            Box,
            FramePoseVector,
            GeometryFrame,
            GeometryInstance,
            ProximityProperties,
            SceneGraph,
        )
        from pydrake.math import (  # type: ignore[import-not-found]
            RigidTransform,
            RotationMatrix,
        )
    except ImportError:
        return _analytic_box_signed_distance(left, left_pose, right, right_pose), "analytic_box"

    scene_graph = SceneGraph()
    source = scene_graph.RegisterSource("robothousegen-placement")
    frames = [
        scene_graph.RegisterFrame(source, GeometryFrame("candidate")),
        scene_graph.RegisterFrame(source, GeometryFrame("obstacle")),
    ]
    geometry_ids = []
    poses = FramePoseVector()
    for index, (item, pose) in enumerate(((left, left_pose), (right, right_pose))):
        dimensions = tuple(item.maximum[axis] - item.minimum[axis] for axis in range(3))
        center_local = tuple((item.minimum[axis] + item.maximum[axis]) / 2.0 for axis in range(3))
        yaw = math.radians(item.yaw_degrees)
        center_world = (
            pose[0] + math.cos(yaw) * center_local[0] - math.sin(yaw) * center_local[1],
            pose[1] + math.sin(yaw) * center_local[0] + math.cos(yaw) * center_local[1],
            pose[2] + center_local[2],
        )
        geometry_id = scene_graph.RegisterGeometry(
            source,
            frames[index],
            GeometryInstance(RigidTransform(), Box(*dimensions), f"box-{index}"),
        )
        scene_graph.AssignRole(source, geometry_id, ProximityProperties())
        geometry_ids.append(geometry_id)
        poses.set_value(
            frames[index],
            RigidTransform(RotationMatrix.MakeZRotation(yaw), center_world),
        )
    context = scene_graph.CreateDefaultContext()
    scene_graph.get_source_pose_port(source).FixValue(context, poses)
    query = scene_graph.get_query_output_port().Eval(context)
    distance = query.ComputeSignedDistancePairClosestPoints(*geometry_ids).distance
    return float(distance), "drake_signed_distance"


def _candidate_xy(
    original: tuple[float, float, float],
    footprint: Polygon,
    feasible: Polygon,
    grid_m: float,
) -> Iterable[tuple[str, float, float]]:
    yield "agent_original", original[0], original[1]
    translated = _translated(footprint, original)
    if not feasible.covers(translated):
        dx = min(0.0, feasible.bounds[2] - translated.bounds[2]) + max(
            0.0, feasible.bounds[0] - translated.bounds[0]
        )
        dy = min(0.0, feasible.bounds[3] - translated.bounds[3]) + max(
            0.0, feasible.bounds[1] - translated.bounds[1]
        )
        yield "nearest_feasible_projection", original[0] + dx, original[1] + dy
    min_x, min_y, max_x, max_y = feasible.bounds
    center = footprint.centroid
    anchors = [
        (min_x - footprint.bounds[0], original[1]),
        (max_x - footprint.bounds[2], original[1]),
        (original[0], min_y - footprint.bounds[1]),
        (original[0], max_y - footprint.bounds[3]),
    ]
    for x, y in anchors:
        yield "wall_anchor", x, y
    nx = max(1, int((max_x - min_x) / grid_m) + 1)
    ny = max(1, int((max_y - min_y) / grid_m) + 1)
    for ix in range(nx):
        for iy in range(ny):
            yield "fixed_grid", min_x + ix * grid_m - center.x, min_y + iy * grid_m - center.y


def solve_deterministic_placements(
    *,
    geometry_evidence: dict[str, Any],
    graph: SceneDependencyGraph,
    policy: DeterministicPlacementPolicy,
    subtree_by_node: dict[str, str] | None = None,
    asset_hashes: dict[str, str] | None = None,
    fixed_obstacles: (
        dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] | None
    ) = None,
    semantic_constraints: list[dict[str, Any]] | None = None,
    optional_entity_ids: set[str] | None = None,
    metric_layout_spec: MetricLayoutSpec | None = None,
    metric_layout_perturbation_attempt: int | None = None,
    robot_id: str | None = None,
    robot_constraints_enabled: bool = True,
) -> PlacementSolution:
    """Solve task-entity transforms without an LLM or nondeterministic search."""

    from packages.robots.task_constraints import get_task_constraints
    support_range = (get_task_constraints(robot_id)["support_height_range_m"]
                     if robot_constraints_enabled else (0., policy.maximum_task_support_height_m))
    started = time.monotonic()
    room, floor_z = _room_polygon(geometry_evidence)
    evidence_room = room
    first_room = next(iter((geometry_evidence.get("rooms") or {}).values()))
    wall_height = float(first_room.get("wall_height") or 0.0)
    ceiling_z = floor_z + wall_height if wall_height > 0 else None
    entities = geometry_evidence.get("entities") or {}
    parents = _parent_map(graph)
    optional_entity_ids = set(optional_entity_ids or set())
    metric_by_id = metric_layout_spec.entity_by_id if metric_layout_spec else {}
    if metric_layout_spec is not None:
        # A metric layout is a hard contract. Optional asset dropping would make
        # the authored scene differ from the blueprint, so every DAG entity is required.
        optional_entity_ids.clear()
        room = Polygon(metric_layout_spec.room_polygon_xy_m)
    unsafe_optional = {
        optional_id
        for optional_id in optional_entity_ids
        if any(
            parent_id == optional_id and child_id not in optional_entity_ids
            for child_id, parent_id in parents.items()
        )
    }
    if unsafe_optional:
        raise ValueError(
            f"optional placement nodes cannot own critical children: {sorted(unsafe_optional)}"
        )
    node_by_id = {node.node_id: node for node in graph.nodes}
    task_support_ids = {
        parent_id
        for child_id, parent_id in parents.items()
        if parent_id is not None and node_by_id[child_id].stage == "manipulation"
    }
    semantic_anchor_ids = {
        str(constraint.get("anchor"))
        for constraint in semantic_constraints or []
        if isinstance(constraint, dict)
        and constraint.get("relation") == "opposite_sides"
        and constraint.get("anchor")
    }
    required = sorted(
        parents,
        key=lambda item: (
            _depth(item, parents),
            0 if item in semantic_anchor_ids else 1,
            item,
        ),
    )
    geometries: dict[str, _Geometry] = {}
    failures: list[str] = []
    dropped_optional_entities: dict[str, str] = {}
    for entity_id in required:
        try:
            geometries[entity_id] = _geometry(entity_id, entities[entity_id])
        except KeyError:
            if entity_id in optional_entity_ids:
                dropped_optional_entities[entity_id] = "missing_geometry"
            else:
                failures.append(f"{entity_id}:missing_geometry")
        except ValueError as error:
            if entity_id in optional_entity_ids:
                dropped_optional_entities[entity_id] = str(error)
            else:
                failures.append(str(error))
    required = [item for item in required if item not in dropped_optional_entities]
    if metric_layout_spec is not None:
        solver_ids = set(required)
        metric_ids = set(metric_by_id)
        for entity_id in sorted(solver_ids - metric_ids):
            failures.append(f"{entity_id}:metric_layout_missing_entity")
        for entity_id in sorted(metric_ids - solver_ids):
            failures.append(f"{entity_id}:metric_layout_entity_not_in_dag")
        room_tolerance = max(0.02, policy.room_containment_tolerance_m)
        if not (
            evidence_room.buffer(room_tolerance).covers(room)
            and room.buffer(room_tolerance).covers(evidence_room)
        ):
            failures.append("world:metric_layout_room_mismatch")
        for entity_id in sorted(solver_ids & metric_ids):
            declared = metric_by_id[entity_id]
            if parents.get(entity_id) != declared.parent_entity_id:
                failures.append(f"{entity_id}:metric_layout_parent_mismatch")
            item = geometries.get(entity_id)
            if item is None:
                continue
            actual_span = (
                item.maximum[0] - item.minimum[0],
                item.maximum[1] - item.minimum[1],
            )
            if metric_layout_spec.footprint_validation_mode == "maximum_envelope":
                footprint_mismatch = any(
                    actual_span[index] - declared.footprint_m[index]
                    > metric_layout_spec.footprint_tolerance_m
                    for index in range(2)
                )
                footprint_failure = "metric_layout_asset_footprint_exceeds_envelope"
            else:
                footprint_mismatch = any(
                    abs(actual_span[index] - declared.footprint_m[index])
                    > metric_layout_spec.footprint_tolerance_m
                    for index in range(2)
                )
                footprint_failure = "metric_layout_asset_footprint_mismatch"
            if footprint_mismatch:
                failures.append(
                    f"{entity_id}:{footprint_failure}:"
                    f"actual={actual_span}:declared={declared.footprint_m}"
                )
            rotated = replace(item, yaw_degrees=declared.yaw_deg)
            local_center = rotated.footprint.centroid
            metric_pose = (
                declared.center_xy_m[0] - float(local_center.x),
                declared.center_xy_m[1] - float(local_center.y),
                item.original[2],
            )
            geometries[entity_id] = replace(rotated, original=metric_pose)
    for obstacle_id, (minimum, maximum) in (fixed_obstacles or {}).items():
        try:
            low = _finite_vector(minimum, name=f"{obstacle_id}:bbox_min")
            high = _finite_vector(maximum, name=f"{obstacle_id}:bbox_max")
            obstacle_footprint = box(low[0], low[1], high[0], high[1])
            if any(high[index] <= low[index] for index in range(3)):
                failures.append(f"{obstacle_id}:empty_bbox")
            elif not room.buffer(policy.room_containment_tolerance_m).covers(obstacle_footprint):
                failures.append(f"{obstacle_id}:outside_room")
        except ValueError as error:
            failures.append(str(error))
    if failures:
        certificate = WorldGeometryCertificate(
            elapsed_s=time.monotonic() - started,
            hard_gates_passed=False,
            room_polygon_xy_m=list(room.exterior.coords),
            transform_sha256=_sha({}),
            failures=sorted(failures),
            dropped_optional_entities=dropped_optional_entities,
            metric_layout_spec_sha256=(
                _sha(metric_layout_spec.model_dump(mode="json"))
                if metric_layout_spec is not None
                else None
            ),
        )
        return PlacementSolution(
            {},
            {},
            certificate,
            metric_layout_spec=metric_layout_spec,
            parent_by_entity=parents,
        )

    clearance_room = room.buffer(-policy.free_wall_clearance_m)
    containment_room = room.buffer(policy.room_containment_tolerance_m)
    placed_shapes: dict[str, Polygon] = {}
    translations: dict[str, tuple[float, float, float]] = {}
    measurements: dict[str, PlacementMeasurement] = {}
    obstacle_shapes = [
        box(low[0], low[1], high[0], high[1]) for low, high in (fixed_obstacles or {}).values()
    ]
    obstacle_geometries = [
        _Geometry(name, low, high, (0.0, 0.0, 0.0), 0.0)
        for name, (low, high) in (fixed_obstacles or {}).items()
    ]
    metric_forbidden_shapes = (
        [Polygon(metric_layout_spec.route_polygon_xy_m)]
        + [Polygon(region.polygon_xy_m) for region in metric_layout_spec.keep_out_regions]
        if metric_layout_spec is not None
        else []
    )
    relation_constraints: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for constraint in semantic_constraints or []:
        if not isinstance(constraint, dict) or constraint.get("relation") not in {
            "clearance",
            "center_distance",
            "opposite_sides",
        }:
            continue
        if constraint.get("relation") == "opposite_sides" and not bool(
            constraint.get("enforce")
        ):
            continue
        subject = str(constraint.get("subject") or "")
        object_id = str(constraint.get("object") or "")
        if subject and object_id:
            relation_constraints[subject].append({**constraint, "other": object_id})
            relation_constraints[object_id].append({**constraint, "other": subject})

    root_ids = [entity_id for entity_id in required if parents.get(entity_id) is None]
    worker_count = max(1, min(8, len(root_ids)))
    start_gate = threading.Event()
    start_lock = threading.Lock()
    started_workers = 0

    def prepare_root_candidates(entity_id: str) -> dict[str, Any]:
        nonlocal started_workers
        item = geometries[entity_id]
        node = node_by_id[entity_id]
        attributes = node.metadata.get("attributes") or {}
        against_wall = bool(attributes.get("against_wall")) or node.stage == "wall_mounted"
        if node.stage == "ceiling_mounted" and ceiling_z is not None:
            z = ceiling_z - item.maximum[2]
        elif node.stage == "wall_mounted":
            z = item.original[2]
        else:
            z = floor_z - item.minimum[2]
        if metric_layout_spec is not None:
            feasible = Polygon(metric_by_id[entity_id].zone_polygon_xy_m).intersection(
                containment_room
            )
        else:
            feasible = (
                containment_room
                if against_wall
                else (clearance_room if not clearance_room.is_empty else containment_room)
            )
        started_unix = time.time()
        with start_lock:
            started_workers += 1
            if started_workers >= worker_count:
                start_gate.set()
        start_gate.wait()
        candidates = (
            [("metric_layout_spec", item.original[0], item.original[1])]
            if metric_layout_spec is not None
            else list(
                _candidate_xy(item.original, item.footprint, feasible, policy.candidate_grid_m)
            )
        )
        candidates.sort(
            key=lambda value: (
                (value[1] - item.original[0]) ** 2 + (value[2] - item.original[1]) ** 2,
                value[0],
                value[1],
                value[2],
            )
        )
        completed_unix = time.time()
        return {
            "z": z,
            "feasible": feasible,
            "against_wall": against_wall,
            "candidates": candidates,
            "interval": {
                "task_id": f"root-candidates:{entity_id}",
                "started_unix": started_unix,
                "completed_unix": completed_unix,
                "duration_s": completed_unix - started_unix,
            },
        }

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        root_candidate_data = dict(
            zip(root_ids, executor.map(prepare_root_candidates, root_ids), strict=True)
        )
    parallel_intervals = [root_candidate_data[item]["interval"] for item in root_ids]

    for entity_id in required:
        item = geometries[entity_id]
        parent_id = parents[entity_id]
        if parent_id in dropped_optional_entities:
            if entity_id in optional_entity_ids:
                dropped_optional_entities[entity_id] = f"parent_dropped:{parent_id}"
                continue
            failures.append(f"{entity_id}:critical_child_of_dropped_parent:{parent_id}")
            continue
        own_failures: list[str] = []
        support_coverage: float | None = None
        com_margin: float | None = None
        candidate_kind = "agent_original"
        narrow_phase_backend = "not_required"
        if parent_id and parent_id in geometries and parent_id in translations:
            parent = geometries[parent_id]
            parent_shape = placed_shapes[parent_id]
            safe_support = parent_shape.buffer(-max(0.0, policy.room_containment_tolerance_m))
            z = translations[parent_id][2] + parent.maximum[2] - item.minimum[2]
            parent_delta = tuple(
                translations[parent_id][index] - parent.original[index] for index in range(3)
            )
            rigid_seed = (
                item.original[0] + parent_delta[0],
                item.original[1] + parent_delta[1],
                item.original[2] + parent_delta[2],
            )
            candidates = (
                [("metric_layout_spec", item.original[0], item.original[1])]
                if metric_layout_spec is not None
                else _candidate_xy(
                    rigid_seed, item.footprint, safe_support, policy.candidate_grid_m
                )
            )
            chosen = None
            sibling_ids = [
                other_id
                for other_id in placed_shapes
                if parents.get(other_id) == parent_id and other_id != parent_id
            ]
            for kind, x, y in candidates:
                shape = _translated(item.footprint, (x, y, z))
                if not safe_support.covers(shape):
                    continue
                collides = False
                for sibling_id in sibling_ids:
                    if not shape.intersects(placed_shapes[sibling_id]):
                        continue
                    distance, narrow_phase_backend = _drake_box_signed_distance(
                        item,
                        (x, y, z),
                        geometries[sibling_id],
                        translations[sibling_id],
                    )
                    if (
                        metric_layout_spec is not None
                        and shape.intersection(placed_shapes[sibling_id]).area > 1.0e-8
                    ) or distance < -policy.penetration_tolerance_m:
                        collides = True
                        break
                if not collides:
                    chosen = (kind, (x, y, z), shape)
                    break
            if chosen is None:
                own_failures.append("support_infeasible")
                pose = (item.original[0], item.original[1], z)
                shape = _translated(item.footprint, pose)
            else:
                candidate_kind, pose, shape = chosen
            intersection = shape.intersection(parent_shape).area
            support_coverage = intersection / max(shape.area, 1.0e-12)
            com_margin = (
                safe_support.boundary.distance(shape.centroid)
                if safe_support.covers(shape.centroid)
                else -1.0
            )
            if support_coverage + 1.0e-9 < 0.8:
                own_failures.append("support_coverage")
            if not safe_support.covers(shape.centroid):
                own_failures.append("center_of_mass")
        else:
            prepared = root_candidate_data[entity_id]
            z = float(prepared["z"])
            feasible = prepared["feasible"]
            against_wall = bool(prepared["against_wall"])
            candidates = prepared["candidates"]
            chosen = None
            existing_ids = [other_id for other_id in placed_shapes if parents.get(other_id) is None]
            existing = [placed_shapes[other_id] for other_id in existing_ids] + obstacle_shapes
            tree = STRtree(existing) if existing else None
            for kind, x, y in candidates:
                shape = _translated(item.footprint, (x, y, z))
                if not feasible.covers(shape):
                    continue
                if any(shape.intersects(forbidden) for forbidden in metric_forbidden_shapes):
                    continue
                wall_gap = room.boundary.distance(shape)
                if against_wall and wall_gap > policy.against_wall_gap_m:
                    continue
                semantic_valid = True
                for constraint in relation_constraints.get(entity_id, []):
                    other_id = str(constraint["other"])
                    if other_id not in placed_shapes:
                        continue
                    relation = str(constraint.get("relation") or "")
                    if relation == "opposite_sides":
                        anchor_id = str(constraint.get("anchor") or "")
                        if anchor_id not in placed_shapes:
                            continue
                        maximum_cosine = float(constraint.get("maximum_cosine") or -0.8)
                        if (
                            _opposition_cosine(
                                shape,
                                placed_shapes[other_id],
                                placed_shapes[anchor_id],
                            )
                            > maximum_cosine
                        ):
                            semantic_valid = False
                            break
                        continue
                    if relation == "center_distance":
                        clearance_distance = shape.centroid.distance(
                            placed_shapes[other_id].centroid
                        )
                    else:
                        clearance_distance = shape.distance(placed_shapes[other_id])
                    minimum_distance = float(constraint.get("minimum_distance_m") or 0.0)
                    maximum_distance = float(constraint.get("maximum_distance_m") or math.inf)
                    if not minimum_distance <= clearance_distance <= maximum_distance:
                        semantic_valid = False
                        break
                if not semantic_valid:
                    continue
                collision = False
                if tree is not None:
                    for index in tree.query(shape):
                        obstacle_index = int(index)
                        if not shape.intersects(existing[obstacle_index]):
                            continue
                        if obstacle_index < len(existing_ids):
                            other_id = existing_ids[obstacle_index]
                            other_geometry = geometries[other_id]
                            other_pose = translations[other_id]
                        else:
                            fixed_index = obstacle_index - len(existing_ids)
                            other_geometry = obstacle_geometries[fixed_index]
                            other_pose = (0.0, 0.0, 0.0)
                        distance, narrow_phase_backend = _drake_box_signed_distance(
                            item, (x, y, z), other_geometry, other_pose
                        )
                        if (
                            metric_layout_spec is not None
                            and shape.intersection(existing[obstacle_index]).area > 1.0e-8
                        ) or distance < -policy.penetration_tolerance_m:
                            collision = True
                            break
                if collision:
                    continue
                chosen = (kind, (x, y, z), shape)
                break
            if chosen is None:
                own_failures.append("collision_or_containment_infeasible")
                pose = (item.original[0], item.original[1], z)
                shape = _translated(item.footprint, pose)
            else:
                candidate_kind, pose, shape = chosen

        placed_shapes[entity_id] = shape
        translations[entity_id] = pose
        min_x, min_y, max_x, max_y = shape.bounds
        world_min = (min_x, min_y, pose[2] + item.minimum[2])
        world_max = (max_x, max_y, pose[2] + item.maximum[2])
        task_support_height = world_max[2] if entity_id in task_support_ids else None
        if not containment_room.covers(shape):
            own_failures.append("outside_room")
        room_margin = room.boundary.distance(shape) if room.covers(shape) else -room.distance(shape)
        floor_gap = None if parent_id else world_min[2] - floor_z
        penetration = max(0.0, floor_z - world_min[2]) if not parent_id else 0.0
        stage = node_by_id[entity_id].stage
        if stage in {"wall_mounted", "ceiling_mounted"}:
            floor_gap = None
            penetration = 0.0
            if world_min[2] < floor_z - policy.penetration_tolerance_m:
                own_failures.append("below_room")
            if ceiling_z is not None and world_max[2] > ceiling_z + policy.penetration_tolerance_m:
                own_failures.append("above_room")
            if (
                stage == "wall_mounted"
                and room.boundary.distance(shape) > policy.against_wall_gap_m
            ):
                own_failures.append("against_wall_gap")
        if floor_gap is not None and floor_gap > policy.floor_gap_m:
            own_failures.append("floor_gap")
        if penetration > policy.penetration_tolerance_m:
            own_failures.append("penetration")
        if (
            task_support_height is not None
            and task_support_height > support_range[1]
        ):
            own_failures.append("task_support_above_robot_workspace")
        if task_support_height is not None and task_support_height < support_range[0]:
            own_failures.append("task_support_below_robot_workspace")
        if own_failures and entity_id in optional_entity_ids:
            dropped_optional_entities[entity_id] = ",".join(sorted(set(own_failures)))
            placed_shapes.pop(entity_id, None)
            translations.pop(entity_id, None)
            continue
        digest_payload = {
            "entity_id": entity_id,
            "translation_m": pose,
            "yaw_deg": item.yaw_degrees,
        }
        measurements[entity_id] = PlacementMeasurement(
            entity_id=entity_id,
            parent_id=parent_id,
            local_bbox_min_m=item.minimum,
            local_bbox_max_m=item.maximum,
            original_translation_m=item.original,
            corrected_translation_m=pose,
            yaw_deg=item.yaw_degrees,
            target_center_xy_m=(
                metric_by_id[entity_id].center_xy_m
                if entity_id in metric_by_id
                else None
            ),
            footprint_polygon_xy_m=[
                (float(x), float(y)) for x, y in list(shape.exterior.coords)[:-1]
            ],
            world_bbox_min_m=world_min,
            world_bbox_max_m=world_max,
            room_boundary_margin_m=room_margin,
            floor_gap_m=floor_gap,
            penetration_m=penetration,
            support_coverage=support_coverage,
            com_margin_m=com_margin,
            task_support_surface_height_m=task_support_height,
            collision_free="collision_or_containment_infeasible" not in own_failures,
            asset_sha256=(asset_hashes or {}).get(entity_id),
            transform_sha256=_sha(digest_payload),
            candidate_kind=candidate_kind,
            narrow_phase_backend=narrow_phase_backend,
            hard_gates_passed=not own_failures,
            failures=sorted(set(own_failures)),
        )
        failures.extend(f"{entity_id}:{failure}" for failure in own_failures)

    semantic_measurements: list[SemanticConstraintMeasurement] = []
    for constraint in semantic_constraints or []:
        if not isinstance(constraint, dict) or constraint.get("relation") not in {
            "clearance",
            "center_distance",
        }:
            continue
        subject = str(constraint.get("subject") or "")
        object_id = str(constraint.get("object") or "")
        constraint_id = str(
            constraint.get("constraint_id") or f"{constraint.get('relation')}:{subject}:{object_id}"
        )
        minimum_distance = float(constraint.get("minimum_distance_m") or 0.0)
        maximum_distance = float(constraint.get("maximum_distance_m") or math.inf)
        if subject not in placed_shapes or object_id not in placed_shapes:
            failures.append(f"semantic_constraint:{constraint_id}:missing_entity")
            continue
        relation = str(constraint.get("relation"))
        measured_distance = float(
            placed_shapes[subject].centroid.distance(placed_shapes[object_id].centroid)
            if relation == "center_distance"
            else placed_shapes[subject].distance(placed_shapes[object_id])
        )
        passed = minimum_distance <= measured_distance <= maximum_distance
        semantic_measurements.append(
            SemanticConstraintMeasurement(
                constraint_id=constraint_id,
                relation=relation,
                subject=subject,
                object=object_id,
                minimum_distance_m=minimum_distance,
                maximum_distance_m=maximum_distance,
                measured_distance_m=measured_distance,
                hard_gates_passed=passed,
            )
        )
        if not passed:
            failures.append(
                f"semantic_constraint:{constraint_id}:clearance={measured_distance:.6f}"
            )

    for constraint in semantic_constraints or []:
        if not isinstance(constraint, dict) or not bool(constraint.get("enforce")):
            continue
        relation = str(constraint.get("relation") or "")
        if relation not in {"facing", "opposite_sides"}:
            continue
        subject = str(constraint.get("subject") or "")
        object_id = str(constraint.get("object") or "")
        constraint_id = str(constraint.get("constraint_id") or f"{relation}:{subject}:{object_id}")
        if subject not in placed_shapes or object_id not in placed_shapes:
            failures.append(f"semantic_constraint:{constraint_id}:missing_entity")
            continue
        if relation == "facing":
            subject_center = placed_shapes[subject].centroid
            object_center = placed_shapes[object_id].centroid
            target_vector = (
                object_center.x - subject_center.x,
                object_center.y - subject_center.y,
            )
            target_norm = math.hypot(*target_vector)
            yaw = math.radians(geometries[subject].yaw_degrees)
            forward_axis = str(constraint.get("forward_axis_local") or "+x").casefold()
            if forward_axis == "+y":
                forward = (-math.sin(yaw), math.cos(yaw))
            elif forward_axis == "-x":
                forward = (-math.cos(yaw), -math.sin(yaw))
            elif forward_axis == "-y":
                forward = (math.sin(yaw), -math.cos(yaw))
            else:
                forward_axis = "+x"
                forward = (math.cos(yaw), math.sin(yaw))
            cosine = (
                (forward[0] * target_vector[0] + forward[1] * target_vector[1]) / target_norm
                if target_norm > 1.0e-9
                else -1.0
            )
            measured_angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
            maximum_angle = float(constraint.get("maximum_angle_degrees") or 35.0)
            passed = measured_angle <= maximum_angle
            semantic_measurements.append(
                SemanticConstraintMeasurement(
                    constraint_id=constraint_id,
                    relation=relation,
                    subject=subject,
                    object=object_id,
                    maximum_angle_degrees=maximum_angle,
                    measured_angle_degrees=measured_angle,
                    forward_axis_local=forward_axis,
                    hard_gates_passed=passed,
                )
            )
            if not passed:
                failures.append(
                    f"semantic_constraint:{constraint_id}:facing_angle={measured_angle:.6f}"
                )
            continue

        anchor = str(constraint.get("anchor") or "")
        if anchor not in placed_shapes:
            failures.append(f"semantic_constraint:{constraint_id}:missing_anchor")
            continue
        measured_cosine = _opposition_cosine(
            placed_shapes[subject],
            placed_shapes[object_id],
            placed_shapes[anchor],
        )
        maximum_cosine = float(constraint.get("maximum_cosine") or -0.8)
        passed = measured_cosine <= maximum_cosine
        semantic_measurements.append(
            SemanticConstraintMeasurement(
                constraint_id=constraint_id,
                relation=relation,
                subject=subject,
                object=object_id,
                anchor=anchor,
                maximum_cosine=maximum_cosine,
                measured_cosine=measured_cosine,
                hard_gates_passed=passed,
            )
        )
        if not passed:
            failures.append(
                f"semantic_constraint:{constraint_id}:opposition_cosine={measured_cosine:.6f}"
            )

    metric_validation: MetricLayoutValidation | None = None
    if metric_layout_spec is not None:
        metric_validation = validate_metric_layout_footprints(
            metric_layout_spec,
            placed_shapes,
            center_tolerance_m=max(0.003, policy.room_containment_tolerance_m),
            perturbation_applied=metric_layout_perturbation_attempt is not None,
            perturbation_attempt=metric_layout_perturbation_attempt,
        )
        failures.extend(metric_validation.failures)
    yaw_degrees = {
        entity_id: geometries[entity_id].yaw_degrees
        for entity_id in translations
    }
    transform_hash = _sha(
        {
            key: {
                "translation_m": translations[key],
                "yaw_deg": yaw_degrees[key],
            }
            for key in sorted(translations)
        }
    )
    elapsed = time.monotonic() - started
    world_certificate = WorldGeometryCertificate(
        elapsed_s=elapsed,
        hard_gates_passed=not failures,
        room_polygon_xy_m=list(room.exterior.coords),
        transform_sha256=transform_hash,
        failures=sorted(set(failures)),
        entities=[measurements[key] for key in sorted(measurements)],
        semantic_constraints=semantic_measurements,
        parallel_intervals=parallel_intervals,
        dropped_optional_entities=dropped_optional_entities,
        metric_layout_spec_sha256=(
            _sha(metric_layout_spec.model_dump(mode="json"))
            if metric_layout_spec is not None
            else None
        ),
        metric_layout_validation=metric_validation,
    )
    return PlacementSolution(
        translations,
        measurements,
        world_certificate,
        yaw_degrees=yaw_degrees,
        metric_layout_spec=metric_layout_spec,
        parent_by_entity=parents,
    )


def write_placement_artifacts(
    output_root: Path,
    solution: PlacementSolution,
    *,
    subtree_by_node: dict[str, str],
) -> dict[str, PlacementCertificate]:
    output_root.mkdir(parents=True, exist_ok=True)
    plan = {
        "schema_version": "1.0",
        "solver": "deterministic_shapely_strtree",
        "api_token_count": 0,
        "entities": [
            {
                "entity_id": entity_id,
                "parent_id": item.parent_id,
                "original_translation_m": item.original_translation_m,
                "corrected_translation_m": item.corrected_translation_m,
                "yaw_deg": item.yaw_deg,
                "target_center_xy_m": item.target_center_xy_m,
                "footprint_polygon_xy_m": item.footprint_polygon_xy_m,
                "candidate_kind": item.candidate_kind,
            }
            for entity_id, item in sorted(solution.measurements.items())
        ],
    }
    atomic_write_text(
        output_root / "constraint_placement_plan.json",
        json.dumps(plan, indent=2, sort_keys=True) + "\n",
    )
    grouped: dict[str, list[PlacementMeasurement]] = defaultdict(list)
    for entity_id, item in solution.measurements.items():
        grouped[subtree_by_node.get(entity_id, "unowned")].append(item)
    certificates: dict[str, PlacementCertificate] = {}
    for subtree_id, items in grouped.items():
        failures = sorted(failure for item in items for failure in item.failures)
        certificate = PlacementCertificate(
            subtree_id=subtree_id,
            elapsed_s=solution.world_certificate.elapsed_s,
            hard_gates_passed=not failures,
            failures=failures,
            entities=sorted(items, key=lambda item: item.entity_id),
        )
        subtree = output_root / "subtrees" / subtree_id
        subtree.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            subtree / "placement_certificate.json",
            certificate.model_dump_json(indent=2) + "\n",
        )
        delta = {
            "schema_version": "1.0",
            "subtree_id": subtree_id,
            "local_coordinates_frozen": True,
            "transforms": {
                item.entity_id: {
                    "translation_m": item.corrected_translation_m,
                    "yaw_deg": item.yaw_deg,
                    "transform_sha256": item.transform_sha256,
                }
                for item in items
            },
        }
        atomic_write_text(
            subtree / "owned_transform_delta.json",
            json.dumps(delta, indent=2, sort_keys=True) + "\n",
        )
        certificates[subtree_id] = certificate
    atomic_write_text(
        output_root / "world_geometry_certificate.json",
        solution.world_certificate.model_dump_json(indent=2) + "\n",
    )
    return certificates


def validate_final_usd_geometry(
    root_usd: Path,
    entity_prim_paths: dict[str, str],
    solution: PlacementSolution,
    certificate_path: Path,
    *,
    tolerance_m: float = 0.003,
) -> WorldGeometryCertificate:
    """Re-measure the composed stage; metadata-only certificates cannot publish."""

    try:
        from pxr import Gf, Usd, UsdGeom  # type: ignore[import-not-found]
    except ImportError as error:  # pragma: no cover - owned by the Isaac/SceneSmith env
        raise RuntimeError("pxr is required for final USD geometry certification") from error
    stage = Usd.Stage.Open(str(root_usd))
    if stage is None:
        raise RuntimeError(f"could not open final USD for certification: {root_usd}")
    cache = UsdGeom.BBoxCache(
        Usd.TimeCode.Default(),
        [UsdGeom.Tokens.default_, UsdGeom.Tokens.render, UsdGeom.Tokens.proxy],
        useExtentsHint=False,
    )
    xform_cache = UsdGeom.XformCache(Usd.TimeCode.Default())
    failures = list(solution.world_certificate.failures)
    usd_transforms: dict[str, tuple[float, float, float]] = {}
    usd_footprints: dict[str, Polygon] = {}
    metric_local_footprints: dict[str, Polygon] = {}
    usd_forward_vectors: dict[str, tuple[float, float]] = {}
    expected_world_transforms: dict[str, tuple[float, float, float]] = {}
    for entity_id, expected in solution.measurements.items():
        authored_path = entity_prim_paths.get(entity_id)
        if not authored_path:
            failures.append(f"{entity_id}:missing_usd_prim_binding")
            continue
        stage_path = authored_path.replace(
            "/World/SceneSmithGenerated/SceneSmith", "/World/SceneSmith", 1
        )
        prim = stage.GetPrimAtPath(stage_path)
        if not prim:
            failures.append(f"{entity_id}:missing_usd_prim")
            continue
        if UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
            failures.append(f"{entity_id}:usd_prim_invisible")
            continue
        aligned = cache.ComputeWorldBound(prim).ComputeAlignedBox()
        minimum = tuple(float(aligned.GetMin()[index]) for index in range(3))
        maximum = tuple(float(aligned.GetMax()[index]) for index in range(3))
        if not all(math.isfinite(value) and abs(value) < 1.0e20 for value in minimum + maximum):
            failures.append(f"{entity_id}:non_finite_usd_bbox")
            continue
        if any(maximum[index] <= minimum[index] for index in range(3)):
            failures.append(f"{entity_id}:empty_usd_bbox")
            continue
        matrix = xform_cache.GetLocalToWorldTransform(prim)
        translation = tuple(float(matrix.ExtractTranslation()[index]) for index in range(3))
        usd_transforms[entity_id] = translation  # type: ignore[assignment]
        expected_payload = prim.GetCustomDataByKey("robothousegen:solver_world_translation_json")
        try:
            expected_translation = _finite_vector(
                json.loads(str(expected_payload)), name=f"{entity_id}:authored_solver_pose"
            )
        except (ValueError, TypeError, json.JSONDecodeError):
            expected_translation = expected.corrected_translation_m
        expected_world_transforms[entity_id] = expected_translation
        frame_offset = tuple(
            expected_translation[index] - expected.corrected_translation_m[index]
            for index in range(3)
        )
        expected_world_min = tuple(
            expected.world_bbox_min_m[index] + frame_offset[index]
            for index in range(3)
        )
        expected_world_max = tuple(
            expected.world_bbox_max_m[index] + frame_offset[index]
            for index in range(3)
        )
        if any(
            abs(minimum[index] - expected_world_min[index]) > tolerance_m
            or abs(maximum[index] - expected_world_max[index]) > tolerance_m
            for index in range(3)
        ):
            failures.append(f"{entity_id}:proxy_canonical_world_bbox_mismatch")
        local_minimum = expected.local_bbox_min_m
        local_maximum = expected.local_bbox_max_m
        footprint_corners = [
            matrix.Transform(Gf.Vec3d(x, y, local_minimum[2]))
            for x, y in (
                (local_minimum[0], local_minimum[1]),
                (local_maximum[0], local_minimum[1]),
                (local_maximum[0], local_maximum[1]),
                (local_minimum[0], local_maximum[1]),
            )
        ]
        usd_footprint = Polygon(
            [(float(point[0]), float(point[1])) for point in footprint_corners]
        ).convex_hull
        if usd_footprint.is_empty or usd_footprint.area <= 0:
            failures.append(f"{entity_id}:empty_usd_footprint")
            continue
        usd_footprints[entity_id] = usd_footprint
        metric_local_footprints[entity_id] = affinity.translate(
            usd_footprint,
            xoff=-frame_offset[0],
            yoff=-frame_offset[1],
        )
        if expected.footprint_polygon_xy_m:
            expected_footprint = affinity.translate(
                Polygon(expected.footprint_polygon_xy_m),
                xoff=frame_offset[0],
                yoff=frame_offset[1],
            )
            if usd_footprint.hausdorff_distance(expected_footprint) > tolerance_m:
                failures.append(f"{entity_id}:usd_oriented_footprint_mismatch")
        # Cache both canonical horizontal axes. The semantic measurement records
        # which native forward axis was certified for this asset.
        for axis_name, local_axis in (
            ("+x", (1.0, 0.0)),
            ("+y", (0.0, 1.0)),
            ("-x", (-1.0, 0.0)),
            ("-y", (0.0, -1.0)),
        ):
            forward = matrix.TransformDir(Gf.Vec3d(local_axis[0], local_axis[1], 0.0))
            forward_norm = math.hypot(float(forward[0]), float(forward[1]))
            if forward_norm > 1.0e-9:
                usd_forward_vectors[f"{entity_id}:{axis_name}"] = (
                    float(forward[0]) / forward_norm,
                    float(forward[1]) / forward_norm,
                )
        room_polygon = affinity.translate(
            Polygon(solution.world_certificate.room_polygon_xy_m),
            xoff=frame_offset[0],
            yoff=frame_offset[1],
        )
        usd_aligned_footprint = box(minimum[0], minimum[1], maximum[0], maximum[1])
        if not room_polygon.buffer(tolerance_m).covers(usd_aligned_footprint):
            failures.append(f"{entity_id}:usd_bbox_outside_room")
        if any(
            abs(translation[index] - expected_translation[index]) > tolerance_m
            for index in range(3)
        ):
            failures.append(f"{entity_id}:usd_transform_mismatch")
    metric_usd_validation: MetricLayoutValidation | None = None
    if solution.metric_layout_spec is not None:
        prior_metric = solution.world_certificate.metric_layout_validation
        metric_usd_validation = validate_metric_layout_footprints(
            solution.metric_layout_spec,
            metric_local_footprints,
            center_tolerance_m=tolerance_m,
            perturbation_applied=bool(
                prior_metric and prior_metric.perturbation_applied
            ),
            perturbation_attempt=(
                prior_metric.perturbation_attempt if prior_metric else None
            ),
        )
        failures.extend(metric_usd_validation.failures)
    state_hash = _sha(
        {key: expected_world_transforms[key] for key in sorted(expected_world_transforms)}
    )
    usd_hash = _sha({key: usd_transforms[key] for key in sorted(usd_transforms)})
    if set(usd_transforms) != set(solution.translations):
        failures.append("world:usd_entity_set_mismatch")
    # Hashes encode independently measured values. Exact hash equality is required
    # after normalizing float precision to the transform gate tolerance.
    normalized_state = {
        key: tuple(round(value, 6) for value in expected_world_transforms[key])
        for key in sorted(expected_world_transforms)
    }
    normalized_usd = {
        key: tuple(round(value, 6) for value in usd_transforms[key])
        for key in sorted(usd_transforms)
    }
    if normalized_state != normalized_usd:
        failures.append("world:state_usd_transform_hash_mismatch")
    usd_semantic_measurements: list[SemanticConstraintMeasurement] = []
    for expected_semantic in solution.world_certificate.semantic_constraints:
        if (
            expected_semantic.subject not in usd_footprints
            or expected_semantic.object not in usd_footprints
        ):
            failures.append(
                f"semantic_constraint:{expected_semantic.constraint_id}:missing_usd_entity"
            )
            continue
        if expected_semantic.relation in {"clearance", "center_distance"}:
            measured = float(
                usd_footprints[expected_semantic.subject].centroid.distance(
                    usd_footprints[expected_semantic.object].centroid
                )
                if expected_semantic.relation == "center_distance"
                else usd_footprints[expected_semantic.subject].distance(
                    usd_footprints[expected_semantic.object]
                )
            )
            semantic_minimum = float(expected_semantic.minimum_distance_m or 0.0)
            semantic_maximum = float(expected_semantic.maximum_distance_m or math.inf)
            passed = (
                semantic_minimum - tolerance_m
                <= measured
                <= semantic_maximum + tolerance_m
            )
            semantic_measurement = expected_semantic.model_copy(
                update={"measured_distance_m": measured, "hard_gates_passed": passed}
            )
            failure_value = measured
        elif expected_semantic.relation == "facing":
            subject_center = usd_footprints[expected_semantic.subject].centroid
            object_center = usd_footprints[expected_semantic.object].centroid
            target = (
                object_center.x - subject_center.x,
                object_center.y - subject_center.y,
            )
            target_norm = math.hypot(*target)
            axis = expected_semantic.forward_axis_local or "+x"
            forward = usd_forward_vectors.get(
                f"{expected_semantic.subject}:{axis}", (0.0, 0.0)
            )
            cosine = (
                (forward[0] * target[0] + forward[1] * target[1]) / target_norm
                if target_norm > 1.0e-9
                else -1.0
            )
            measured = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
            semantic_maximum = float(expected_semantic.maximum_angle_degrees or 35.0)
            passed = measured <= semantic_maximum + 0.1
            semantic_measurement = expected_semantic.model_copy(
                update={"measured_angle_degrees": measured, "hard_gates_passed": passed}
            )
            failure_value = measured
        else:
            anchor = expected_semantic.anchor or ""
            if anchor not in usd_footprints:
                failures.append(
                    f"semantic_constraint:{expected_semantic.constraint_id}:missing_usd_anchor"
                )
                continue
            anchor_center = usd_footprints[anchor].centroid
            subject_center = usd_footprints[expected_semantic.subject].centroid
            object_center = usd_footprints[expected_semantic.object].centroid
            left = (subject_center.x - anchor_center.x, subject_center.y - anchor_center.y)
            right = (object_center.x - anchor_center.x, object_center.y - anchor_center.y)
            denominator = math.hypot(*left) * math.hypot(*right)
            measured = (
                (left[0] * right[0] + left[1] * right[1]) / denominator
                if denominator > 1.0e-9
                else 1.0
            )
            semantic_maximum = float(expected_semantic.maximum_cosine or -0.8)
            passed = measured <= semantic_maximum + 1.0e-3
            semantic_measurement = expected_semantic.model_copy(
                update={"measured_cosine": measured, "hard_gates_passed": passed}
            )
            failure_value = measured
        usd_semantic_measurements.append(semantic_measurement)
        if not passed:
            failures.append(
                f"semantic_constraint:{expected_semantic.constraint_id}:"
                f"usd_{expected_semantic.relation}="
                f"{failure_value:.6f}"
            )
    certificate = solution.world_certificate.model_copy(
        update={
            "state_transform_sha256": state_hash,
            "usd_transform_sha256": usd_hash,
            "usd_validation_passed": not failures,
            "hard_gates_passed": not failures,
            "failures": sorted(set(failures)),
            "semantic_constraints": usd_semantic_measurements,
            "metric_layout_validation": metric_usd_validation,
        }
    )
    atomic_write_text(certificate_path, certificate.model_dump_json(indent=2) + "\n")
    return certificate
