from __future__ import annotations

import hashlib
import json
import math
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

from shapely.geometry import Polygon  # type: ignore[import-untyped]

from packages.core.contracts import (
    AssetLockEntry,
    RobotStart,
    SceneBundle,
    SceneRuntimeBindings,
    canonical_sha256,
)
from packages.core.files import atomic_write_text
from packages.plugins.tasks.base import TaskPluginCompilation, TaskPluginSpec
from packages.providers.scenes import MetricV2Provider, SceneSmithVisualProvider
from packages.scene_generation.metric_layout import MetricEntityLayout, MetricLayoutSpec
from packages.scene_generation.motifs import LayeredScenePlan
from packages.scene_generation.multi_room import (
    MultiRoomMetricLayoutSpec,
    build_multi_room_validation_report,
    door_leaf_polygon,
    multi_room_wall_runs,
)
from packages.validators import validate_task_plugin_compilation

BASE_LAYER_ORDER = (
    "physics_overrides",
    "task",
    "regions",
    "semantics",
    "furniture",
    "architecture",
    "materials",
    "wallpaper",
    "lighting",
    "decor",
    "exterior",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _usd_identifier(value: str) -> str:
    sanitized = "".join(
        character if character.isalnum() or character == "_" else "_" for character in value
    )
    if not sanitized:
        raise ValueError("USD identifier cannot be empty")
    return sanitized if not sanitized[0].isdigit() else f"_{sanitized}"


def _usd_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _polygon_mesh(
    name: str,
    points: list[tuple[float, float]],
    z: float,
    *,
    collision: bool = False,
) -> str:
    vertices = ", ".join(f"({x:.9g}, {y:.9g}, {z:.9g})" for x, y in points)
    indices = ", ".join(str(index) for index in range(len(points)))
    schemas = ' (\n        prepend apiSchemas = ["PhysicsCollisionAPI"]\n    )' if collision else ""
    collision_attribute = "\n        bool physics:collisionEnabled = true" if collision else ""
    return (
        f'    def Mesh "{_usd_identifier(name)}"{schemas} {{\n'
        f"        point3f[] points = [{vertices}]\n"
        f"        int[] faceVertexCounts = [{len(points)}]\n"
        f"        int[] faceVertexIndices = [{indices}]\n"
        '        uniform token subdivisionScheme = "none"\n'
        f"        bool doubleSided = true{collision_attribute}\n"
        "    }"
    )


def _wall_cube(
    name: str,
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    thickness_m: float,
    height_m: float,
    base_elevation_m: float,
) -> str:
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length = math.hypot(dx, dy)
    center_x = (start[0] + end[0]) / 2.0
    center_y = (start[1] + end[1]) / 2.0
    yaw = math.degrees(math.atan2(dy, dx))
    return (
        f'    def Cube "{_usd_identifier(name)}" (\n'
        '        prepend apiSchemas = ["PhysicsCollisionAPI"]\n'
        "    ) {\n"
        "        double size = 1\n"
        "        bool physics:collisionEnabled = true\n"
        "        double3 xformOp:translate = "
        f"({center_x:.9g}, {center_y:.9g}, "
        f"{base_elevation_m + height_m / 2.0:.9g})\n"
        f"        float xformOp:rotateZ = {yaw:.9g}\n"
        f"        float3 xformOp:scale = ({length:.9g}, {thickness_m:.9g}, "
        f"{height_m:.9g})\n"
        "        uniform token[] xformOpOrder = "
        '["xformOp:translate", "xformOp:rotateZ", "xformOp:scale"]\n'
        "    }"
    )


def _single_room_architecture_layer(layout: MetricLayoutSpec) -> str:
    height = float(layout.room_dimensions_m[2])
    wall_thickness = 0.08
    walls: list[str] = []
    points = layout.room_polygon_xy_m
    for index, (start, end) in enumerate(zip(points, [*points[1:], points[0]], strict=True)):
        walls.append(
            _wall_cube(
                f"Wall_{index:03d}",
                start,
                end,
                thickness_m=wall_thickness,
                height_m=height,
                base_elevation_m=0.0,
            )
        )
    floor = _polygon_mesh("Floor", points, 0.0, collision=True)
    return (
        '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n\n'
        'over Xform "World" {\n'
        '    def Xform "Architecture" {\n'
        f"{floor}\n" + "\n".join(walls) + "\n    }\n}\n"
    )


def _multi_room_architecture_layer(layout: MultiRoomMetricLayoutSpec) -> str:
    rooms = [
        _polygon_mesh(
            f"Room_{room.room_id}_Floor",
            room.floor_polygon_xy_m,
            room.floor_elevation_m,
            collision=True,
        )
        for room in layout.rooms
    ]
    walls = [
        _wall_cube(
            f"Wall_{index:03d}",
            run.start_xy_m,
            run.end_xy_m,
            thickness_m=layout.wall_thickness_m,
            height_m=run.height_m,
            base_elevation_m=run.floor_elevation_m,
        )
        for index, run in enumerate(multi_room_wall_runs(layout))
    ]
    room_by_id = layout.room_by_id
    portals: list[str] = []
    for portal in layout.portals:
        owners = (room_by_id[portal.room_a_id], room_by_id[portal.room_b_id])
        wall_height = min(room.height_m for room in owners)
        floor_elevation = max(room.floor_elevation_m for room in owners)
        lintel_height = wall_height - portal.clear_height_m
        if lintel_height > 0.01:
            portals.append(
                _wall_cube(
                    f"Portal_{portal.portal_id}_Lintel",
                    portal.opening_segment_xy_m[0],
                    portal.opening_segment_xy_m[1],
                    thickness_m=layout.wall_thickness_m,
                    height_m=lintel_height,
                    base_elevation_m=floor_elevation + portal.clear_height_m,
                )
            )
        if portal.kind != "door":
            continue
        swing_room = Polygon(room_by_id[portal.swing_room_id or ""].floor_polygon_xy_m)
        leaf = door_leaf_polygon(portal, swing_room).minimum_rotated_rectangle
        coordinates = list(leaf.exterior.coords)[:-1]
        edges = [
            (
                coordinates[index],
                coordinates[(index + 1) % len(coordinates)],
            )
            for index in range(len(coordinates))
        ]
        start, end = max(
            edges,
            key=lambda edge: math.dist(edge[0], edge[1]),
        )
        center = leaf.centroid
        yaw = math.degrees(math.atan2(end[1] - start[1], end[0] - start[0]))
        leaf_height = min(portal.clear_height_m - 0.04, 2.05)
        portals.append(
            f'    def Xform "Portal_{_usd_identifier(portal.portal_id)}" {{\n'
            f'        custom string robothousegen_portal_id = "{_usd_string(portal.portal_id)}"\n'
            f'        custom string robothousegen_room_a_id = "{_usd_string(portal.room_a_id)}"\n'
            f'        custom string robothousegen_room_b_id = "{_usd_string(portal.room_b_id)}"\n'
            '        def Cube "DoorLeaf" (\n'
            '            prepend apiSchemas = ["PhysicsCollisionAPI"]\n'
            "        ) {\n"
            "            double size = 1\n"
            "            bool physics:collisionEnabled = true\n"
            "            double3 xformOp:translate = "
            f"({center.x:.9g}, {center.y:.9g}, "
            f"{floor_elevation + leaf_height / 2.0:.9g})\n"
            f"            float xformOp:rotateZ = {yaw:.9g}\n"
            f"            float3 xformOp:scale = ({portal.clear_width_m:.9g}, "
            f"{portal.wall_thickness_m * 0.44:.9g}, {leaf_height:.9g})\n"
            "            uniform token[] xformOpOrder = "
            '["xformOp:translate", "xformOp:rotateZ", "xformOp:scale"]\n'
            "        }\n"
            "    }"
        )
    return (
        '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n\n'
        'over Xform "World" {\n'
        '    def Xform "Architecture" {\n'
        '        def Scope "Rooms" {\n' + "\n".join(rooms) + "\n        }\n"
        '        def Scope "Walls" {\n' + "\n".join(walls) + "\n        }\n"
        '        def Scope "Portals" {\n' + "\n".join(portals) + "\n        }\n"
        "    }\n}\n"
    )


def _architecture_layer(
    layout: MetricLayoutSpec | MultiRoomMetricLayoutSpec,
) -> str:
    if isinstance(layout, MultiRoomMetricLayoutSpec):
        return _multi_room_architecture_layer(layout)
    return _single_room_architecture_layer(layout)


def _asset_by_entity(asset_lock: list[AssetLockEntry]) -> dict[str, AssetLockEntry]:
    bound: dict[str, AssetLockEntry] = {}
    for item in asset_lock:
        entity_ids = item.entity_ids or [item.role]
        for entity_id in entity_ids:
            if entity_id in bound:
                raise ValueError(f"multiple asset locks bind entity {entity_id}")
            bound[entity_id] = item
    return bound


def _entity_xform(entity: MetricEntityLayout, lock: AssetLockEntry | None) -> str:
    name = _usd_identifier(entity.entity_id)
    translation_z = entity.base_elevation_m
    reference = ""
    owns_reference = bool(
        lock is not None
        and lock.asset_uri
        and (not lock.entity_ids or entity.entity_id == lock.role)
    )
    if owns_reference and lock is not None:
        asset_uri = lock.asset_uri
        if asset_uri is None:
            raise AssertionError("asset URI was narrowed above")
        reference = f" (\n        prepend references = @{_usd_string(asset_uri)}@\n    )"
    dimensions = entity.dimensions_m or (entity.footprint_m[0], entity.footprint_m[1], 0.1)
    proxy = ""
    if not reference:
        translation_z = entity.base_elevation_m + dimensions[2] / 2.0
        proxy = (
            '\n        def Cube "LayoutProxy" {\n'
            '            uniform token purpose = "guide"\n'
            "            double size = 1\n"
            "            float3 xformOp:scale = "
            f"({dimensions[0]:.9g}, {dimensions[1]:.9g}, {dimensions[2]:.9g})\n"
            '            uniform token[] xformOpOrder = ["xformOp:scale"]\n'
            "        }"
        )
    asset_id = lock.asset_id if lock is not None else entity.asset_id or "unbound"
    asset_hash = lock.asset_sha256 if lock is not None else entity.asset_sha256 or ""
    room_metadata = (
        f'        custom string robothousegen_room_id = "{_usd_string(entity.room_id)}"\n'
        if entity.room_id
        else ""
    )
    return (
        f'    def Xform "{name}"{reference} {{\n'
        f'        custom string robothousegen_entity_id = "{_usd_string(entity.entity_id)}"\n'
        f"{room_metadata}"
        f'        custom string robothousegen_asset_id = "{_usd_string(asset_id)}"\n'
        f'        custom string robothousegen_asset_sha256 = "{_usd_string(asset_hash)}"\n'
        "        double3 xformOp:translate = "
        f"({entity.center_xy_m[0]:.9g}, {entity.center_xy_m[1]:.9g}, "
        f"{translation_z:.9g})\n"
        f"        float xformOp:rotateZ = {entity.yaw_deg:.9g}\n"
        '        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:rotateZ"]'
        f"{proxy}\n"
        "    }"
    )


def _furniture_layer(
    layout: MetricLayoutSpec | MultiRoomMetricLayoutSpec,
    asset_lock: list[AssetLockEntry],
) -> str:
    bound = _asset_by_entity(asset_lock)
    bodies = [_entity_xform(entity, bound.get(entity.entity_id)) for entity in layout.entities]
    return (
        '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n\n'
        'over Xform "World" {\n    def Xform "Entities" {\n' + "\n".join(bodies) + "\n    }\n}\n"
    )


def _validate_asset_payloads(asset_lock: list[AssetLockEntry]) -> None:
    checked: set[tuple[str, str]] = set()
    for item in asset_lock:
        identity = (item.asset_id, item.asset_sha256)
        if identity in checked:
            continue
        checked.add(identity)
        if not item.asset_uri:
            raise ValueError(f"asset lock has no immutable payload URI: {item.asset_id}")
        if "://" in item.asset_uri:
            continue
        payload = Path(item.asset_uri).expanduser()
        if not payload.is_absolute():
            payload = payload.resolve()
        if not payload.is_file():
            raise FileNotFoundError(f"locked asset payload is missing: {payload}")
        digest = _sha256(payload)
        if digest != item.asset_sha256:
            raise ValueError(
                f"locked asset payload hash differs for {item.asset_id}: "
                f"{digest} != {item.asset_sha256}"
            )


def _regions_layer(
    layout: MetricLayoutSpec | MultiRoomMetricLayoutSpec,
) -> str:
    bodies = [
        _polygon_mesh(f"Zone_{zone.zone_id}", zone.polygon_xy_m, 0.002) for zone in layout.zones
    ]
    if isinstance(layout, MultiRoomMetricLayoutSpec):
        bodies.extend(
            _polygon_mesh(
                f"RoomRegion_{room.room_id}",
                room.floor_polygon_xy_m,
                room.floor_elevation_m + 0.001,
            )
            for room in layout.rooms
        )
        bodies.extend(
            _polygon_mesh(
                f"DoorSweep_{portal.portal_id}",
                portal.swing_polygon_xy_m,
                layout.room_by_id[portal.swing_room_id or ""].floor_elevation_m + 0.006,
            )
            for portal in layout.portals
            if portal.kind == "door"
        )
    bodies.append(_polygon_mesh("NavigationRoute", layout.route_polygon_xy_m, 0.004))
    bodies.extend(
        _polygon_mesh(f"KeepOut_{region.region_id}", region.polygon_xy_m, 0.006)
        for region in layout.keep_out_regions
    )
    return (
        '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n\n'
        'over Xform "World" {\n    def Scope "Regions" {\n' + "\n".join(bodies) + "\n    }\n}\n"
    )


def _metadata_layer(role: str, task_id: str) -> str:
    return (
        '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n'
        "    customLayerData = {\n"
        f'        string robothousegen_task_id = "{_usd_string(task_id)}"\n'
        f'        string robothousegen_layer_role = "{_usd_string(role)}"\n'
        "    }\n)\n"
    )


def _root_layer(layer_uris: dict[str, str]) -> str:
    ordered = [layer_uris[name] for name in BASE_LAYER_ORDER if name in layer_uris]
    sublayers = ",\n        ".join(f"@{_usd_string(uri)}@" for uri in ordered)
    return (
        '#usda 1.0\n(\n    defaultPrim = "World"\n    metersPerUnit = 1\n'
        f"    subLayers = [\n        {sublayers}\n    ]\n"
        '    upAxis = "Z"\n)\n\ndef Xform "World" {}\n'
    )


class SceneBundleCompiler:
    """Compile immutable Metric V2/V3 truth into a robot-free SceneBundle directory."""

    version = "3.0"

    def compile(
        self,
        *,
        plugin_spec: TaskPluginSpec,
        compilation: TaskPluginCompilation,
        metric_layout: MetricLayoutSpec | MultiRoomMetricLayoutSpec,
        output_dir: Path,
        asset_lock: list[AssetLockEntry],
        robot_start: RobotStart | None = None,
        visual_provider_config: dict[str, object] | None = None,
        require_asset_locks: bool = True,
        verify_asset_payloads: bool = True,
        runtime_bindings: SceneRuntimeBindings | None = None,
        layered_scene_plan: LayeredScenePlan | None = None,
    ) -> SceneBundle:
        output_dir = output_dir.resolve()
        if output_dir.exists():
            raise FileExistsError(f"refusing to overwrite SceneBundle output: {output_dir}")
        output_dir.parent.mkdir(parents=True, exist_ok=True)

        task_entities = {
            entity.entity_id
            for entity in compilation.task_spec.entities
            if entity.required and entity.role not in {"REGION", "ROBOT"}
        }
        layout_entities = {entity.entity_id for entity in metric_layout.entities}
        if task_entities != layout_entities:
            raise ValueError(
                "MetricLayoutSpec entity set differs from required TaskSpec entities: "
                f"task_only={sorted(task_entities - layout_entities)} "
                f"layout_only={sorted(layout_entities - task_entities)}"
            )
        if isinstance(metric_layout, MultiRoomMetricLayoutSpec):
            available_rooms = {
                value for room in metric_layout.rooms for value in (room.room_id, room.room_type)
            }
            missing_rooms = set(compilation.task_spec.required_rooms) - available_rooms
            if missing_rooms:
                raise ValueError(
                    "TaskSpec requires rooms absent from multi-room layout: "
                    f"{sorted(missing_rooms)}"
                )
            layout_entity_by_id = metric_layout.entity_by_id
            room_by_id = metric_layout.room_by_id
            for task_entity in compilation.task_spec.entities:
                declared_room = task_entity.attributes.get("room")
                if (
                    not isinstance(declared_room, str)
                    or task_entity.entity_id not in layout_entity_by_id
                ):
                    continue
                layout_entity = layout_entity_by_id[task_entity.entity_id]
                room_id = layout_entity.room_id or ""
                room = room_by_id.get(room_id)
                if room is None or declared_room not in {room.room_id, room.room_type}:
                    raise ValueError(
                        f"TaskSpec entity {task_entity.entity_id} room differs from layout"
                    )
        bound = _asset_by_entity(asset_lock)
        missing = layout_entities - set(bound)
        if require_asset_locks and missing:
            raise ValueError(f"required scene entities have no asset lock: {sorted(missing)}")
        if verify_asset_payloads:
            _validate_asset_payloads(asset_lock)
        for entity in metric_layout.entities:
            lock = bound.get(entity.entity_id)
            if entity.asset_locked and (
                lock is None
                or lock.asset_id != entity.asset_id
                or lock.asset_sha256 != entity.asset_sha256
            ):
                raise ValueError(f"asset lock does not match MetricLayoutSpec: {entity.entity_id}")

        validation = validate_task_plugin_compilation(plugin_spec, compilation)
        if not validation.passed:
            raise ValueError("task plugin static validation failed")
        if runtime_bindings is not None:
            if runtime_bindings.task_id != compilation.task_spec.task_id:
                raise ValueError("runtime bindings task_id differs from TaskSpec")
            bound_entities = {item.entity_id for item in runtime_bindings.entity_bindings}
            if bound_entities != layout_entities:
                raise ValueError(
                    "runtime binding entity set differs from MetricLayoutSpec: "
                    f"missing={sorted(layout_entities - bound_entities)} "
                    f"extra={sorted(bound_entities - layout_entities)}"
                )
        elif "joint_position" in compilation.evaluator_spec.required_observation_streams:
            raise ValueError("joint-position evaluator requires explicit runtime USD bindings")
        if layered_scene_plan is not None:
            if layered_scene_plan.task_id != compilation.task_spec.task_id:
                raise ValueError("layered scene plan task_id differs from TaskSpec")
            expected_layout_hash = canonical_sha256(metric_layout.model_dump(mode="json"))
            if layered_scene_plan.metric_layout_sha256 != expected_layout_hash:
                raise ValueError("layered scene plan is not bound to MetricLayoutSpec")
        staging = output_dir.parent / f".{output_dir.name}.tmp-{uuid.uuid4().hex[:12]}"
        staging.mkdir(parents=False, exist_ok=False)
        manifests = staging / "manifests"
        layers = staging / "layers"
        manifests.mkdir()
        layers.mkdir()
        layer_uris = {
            "root": "root.usda",
            **{name: f"layers/{name}.usda" for name in BASE_LAYER_ORDER},
        }
        atomic_write_text(layers / "architecture.usda", _architecture_layer(metric_layout))
        atomic_write_text(layers / "furniture.usda", _furniture_layer(metric_layout, asset_lock))
        atomic_write_text(layers / "regions.usda", _regions_layer(metric_layout))
        for name in set(BASE_LAYER_ORDER) - {"architecture", "furniture", "regions"}:
            atomic_write_text(
                layers / f"{name}.usda",
                _metadata_layer(name, compilation.task_spec.task_id),
            )
        atomic_write_text(staging / "root.usda", _root_layer(layer_uris))
        atomic_write_text(
            manifests / "metric_layout_spec.json",
            metric_layout.model_dump_json(indent=2) + "\n",
        )
        atomic_write_text(
            manifests / "task_spec.json",
            compilation.task_spec.model_dump_json(indent=2) + "\n",
        )
        atomic_write_text(
            manifests / "scene_requirements.json",
            compilation.scene_requirements.model_dump_json(indent=2) + "\n",
        )
        atomic_write_text(
            manifests / "evaluator_spec.json",
            compilation.evaluator_spec.model_dump_json(indent=2) + "\n",
        )
        atomic_write_text(
            manifests / "oracle_witness.json",
            json.dumps(compilation.witness, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
        atomic_write_text(
            manifests / "asset_lock.json",
            json.dumps(
                [item.model_dump(mode="json") for item in asset_lock],
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
        atomic_write_text(
            manifests / "task_plugin_static_validation.json",
            validation.model_dump_json(indent=2) + "\n",
        )
        multi_room_validation: dict[str, object] | None = None
        if isinstance(metric_layout, MultiRoomMetricLayoutSpec):
            multi_room_validation = build_multi_room_validation_report(metric_layout)
            if not multi_room_validation["passed"]:
                raise ValueError("multi-room hard validation failed")
            atomic_write_text(
                manifests / "multi_room_validation.json",
                json.dumps(
                    multi_room_validation,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
                + "\n",
            )
        if runtime_bindings is not None:
            atomic_write_text(
                manifests / "runtime_bindings.json",
                runtime_bindings.model_dump_json(indent=2) + "\n",
            )
        if layered_scene_plan is not None:
            atomic_write_text(
                manifests / "layered_scene_plan.json",
                layered_scene_plan.model_dump_json(indent=2) + "\n",
            )

        geometry_lock = MetricV2Provider().lock(
            metric_layout,
            {
                "task_plugin": compilation.plugin_id,
                "task_plugin_version": compilation.plugin_version,
                "compiler_version": self.version,
                "topology_kind": (
                    "multi_room"
                    if isinstance(metric_layout, MultiRoomMetricLayoutSpec)
                    else "single_room"
                ),
            },
        )
        provider_locks = [geometry_lock]
        if visual_provider_config is not None:
            provider_locks.append(
                SceneSmithVisualProvider().lock(geometry_lock, visual_provider_config)
            )
        artifact_hashes = {
            path.relative_to(staging).as_posix(): _sha256(path)
            for path in sorted(staging.rglob("*"))
            if path.is_file()
        }
        stance_zone = (
            compilation.scene_requirements.stance_zones[0]
            if compilation.scene_requirements.stance_zones
            else None
        )
        start = robot_start or RobotStart(
            translation_m=(
                float(metric_layout.robot_start_xy_m[0]),
                float(metric_layout.robot_start_xy_m[1]),
                0.0,
            ),
            yaw_deg=0.0,
            stance_zone=stance_zone,
        )
        bundle = SceneBundle(
            bundle_id=f"bundle.{compilation.task_spec.task_id.removeprefix('task-')}",
            scene_id=f"scene-{compilation.task_spec.task_id.removeprefix('task-')}",
            task_spec=compilation.task_spec,
            scene_requirements=compilation.scene_requirements,
            metric_layout_spec=metric_layout,
            evaluator_spec=compilation.evaluator_spec,
            provider_locks=provider_locks,
            layer_uris=layer_uris,
            asset_lock=asset_lock,
            robot_start=start,
            runtime_bindings_uri=(
                "manifests/runtime_bindings.json" if runtime_bindings is not None else None
            ),
            layered_scene_plan_uri=(
                "manifests/layered_scene_plan.json" if layered_scene_plan is not None else None
            ),
            validation_report_uris=[
                "manifests/task_plugin_static_validation.json",
                *(
                    ["manifests/multi_room_validation.json"]
                    if multi_room_validation is not None
                    else []
                ),
            ],
            provenance={
                "compiler": f"SceneBundleCompiler/{self.version}",
                "compiled_at": datetime.now(UTC).isoformat(),
                "metric_layout_sha256": canonical_sha256(metric_layout),
                "task_spec_sha256": canonical_sha256(compilation.task_spec),
                "runtime_bindings_sha256": (
                    canonical_sha256(runtime_bindings) if runtime_bindings is not None else None
                ),
                "layered_scene_plan_sha256": (
                    canonical_sha256(layered_scene_plan) if layered_scene_plan is not None else None
                ),
                "artifact_sha256": artifact_hashes,
                "output_policy": "new-directory-atomic-rename",
                "robot_included": False,
                "topology": (
                    {
                        "kind": "multi_room",
                        "room_count": len(metric_layout.rooms),
                        "portal_count": len(metric_layout.portals),
                        "route_room_ids": metric_layout.route_room_ids,
                        "route_portal_ids": metric_layout.route_portal_ids,
                    }
                    if isinstance(metric_layout, MultiRoomMetricLayoutSpec)
                    else {"kind": "single_room", "room_count": 1}
                ),
            },
        )
        atomic_write_text(
            manifests / "scene_bundle.json",
            bundle.model_dump_json(indent=2) + "\n",
        )
        if output_dir.exists():
            raise FileExistsError(
                f"SceneBundle destination appeared during compilation: {output_dir}"
            )
        os.replace(staging, output_dir)
        return bundle
