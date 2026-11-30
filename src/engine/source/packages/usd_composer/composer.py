from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from packages.core.files import atomic_write_text
from packages.robots.profiles import get_robot_profile
from packages.schemas.models import (
    RobotSpawnSpec,
    SceneLayerPlan,
    SceneManifest,
    TaskEntity,
    TaskSpec,
)

LAYER_NAMES = (
    # USD sublayers are strongest-first.  Keep physical invariants stronger
    # than appearance, and keep both task-owned override layers stronger than
    # imported/generated geometry.
    "physics_overrides",
    "materials",
    "room",
    "furniture",
    "clutter",
    "task",
    "regions",
    "semantics",
    "lighting",
    "robot",
)


class USDComposer:
    """Create a compositional USD skeleton without requiring Isaac or pxr."""

    def compose(
        self,
        task: TaskSpec,
        output_dir: Path,
        robot_id: str,
        robot_spawn: RobotSpawnSpec | None = None,
    ) -> SceneManifest:
        layers_dir = output_dir / "layers"
        manifests_dir = output_dir / "manifests"
        layers_dir.mkdir(parents=True, exist_ok=True)
        manifests_dir.mkdir(parents=True, exist_ok=True)
        spawn = _resolve_robot_spawn(robot_id, robot_spawn)
        packaged_asset_uri, source_asset = _stage_robot_asset(
            output_dir, robot_id, spawn.asset_uri
        )
        layers: dict[str, str] = {}
        for name in LAYER_NAMES:
            relative = f"layers/{name}.usda"
            layers[name] = relative
            body = self._layer_body(name, task, robot_id, spawn, packaged_asset_uri)
            atomic_write_text(output_dir / relative, body)

        sublayers = ",\n        ".join(f"@{uri}@" for uri in layers.values())
        root = (
            '#usda 1.0\n(\n    defaultPrim = "World"\n    metersPerUnit = 1\n'
            f'    subLayers = [\n        {sublayers}\n    ]\n    upAxis = "Z"\n)\n\n'
            'def Xform "World" {}\n'
        )
        atomic_write_text(output_dir / "root.usda", root)
        digest = hashlib.sha256()
        digest.update(task.model_dump_json().encode())
        for name in LAYER_NAMES:
            digest.update((output_dir / layers[name]).read_bytes())
        manifest = SceneManifest(
            scene_id=f"scene-{task.task_id.removeprefix('task-')}",
            task_id=task.task_id,
            random_seed=task.random_seed,
            layer_plan=SceneLayerPlan(layers=layers),
            entity_prim_paths={
                entity.entity_id: f"/World/Entities/{_usd_identifier(entity.entity_id)}"
                for entity in task.entities
            },
            robot_prim_path="/World/Robot",
            source_checkpoints={
                "robot_profile": robot_id,
                "robot_asset": source_asset or "unavailable",
            },
            content_hash=digest.hexdigest(),
        )
        atomic_write_text(
            manifests_dir / "scene.json",
            json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True),
        )
        atomic_write_text(
            manifests_dir / "robot.json",
            json.dumps(
                {
                    "schema_version": "1.0",
                    "robot_id": robot_id,
                    "prim_path": manifest.robot_prim_path,
                    "translation_m": list(spawn.translation_m),
                    "rotation_rpy_deg": list(spawn.rotation_rpy_deg),
                    "source_asset_uri": source_asset,
                    "packaged_asset_uri": packaged_asset_uri,
                    "embodiment_plugin": _robot_embodiment_plugin(robot_id),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
        return manifest

    @staticmethod
    def _layer_body(
        name: str,
        task: TaskSpec,
        robot_id: str,
        robot_spawn: RobotSpawnSpec,
        robot_asset_uri: str | None,
    ) -> str:
        if name in {"task", "regions"}:
            role = "REGION" if name == "regions" else None
            procedural_entities = [
                entity
                for entity in task.entities
                if (entity.role == role if role else entity.role != "REGION")
                and "procedural_geometry" in entity.attributes
            ]
            return _procedural_layer(procedural_entities)
        if name == "semantics":
            semantic_entities = "\n".join(
                f'        def Xform "{entity.entity_id}" {{}}' for entity in task.entities
            )
            return (
                '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n'
                'over Xform "World" {\n    def Xform "Entities" {\n'
                f"{semantic_entities}\n"
                "    }\n}\n"
            )
        if name == "robot":
            reference = (
                f" (\n        prepend references = @{robot_asset_uri}@\n    )"
                if robot_asset_uri
                else ""
            )
            translation = ", ".join(str(value) for value in robot_spawn.translation_m)
            rotation = ", ".join(str(value) for value in robot_spawn.rotation_rpy_deg)
            return (
                '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n'
                f'over Xform "World" {{\n    def Xform "Robot"{reference} {{\n'
                f'        custom string robothousegen_robot_id = "{robot_id}"\n'
                f"        double3 xformOp:translate = ({translation})\n"
                f"        float3 xformOp:rotateXYZ = ({rotation})\n"
                '        uniform token[] xformOpOrder = '
                '["xformOp:translate", "xformOp:rotateXYZ"]\n'
                "    }\n}\n"
            )
        if name == "physics_overrides":
            return (
                '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n'
                'over Xform "World" {\n'
                '    def PhysicsScene "PhysicsScene" {\n'
                "        vector3f physics:gravityDirection = (0, 0, -1)\n"
                "        float physics:gravityMagnitude = 9.81\n"
                "        bool physxScene:enableGPUDynamics = false\n"
                '        uniform token physxScene:broadphaseType = "MBP"\n'
                "    }\n}\n"
            )
        return (
            '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n'
            "    customLayerData = {\n"
            f'        string robothousegen_task_id = "{task.task_id}"\n'
            f'        string robothousegen_layer_role = "{name}"\n'
            f'        string robothousegen_robot_id = "{robot_id}"\n'
            "    }\n)\n"
        )


def _robot_metadata(robot_id: str) -> dict[str, object]:
    """Unknown replaceable robots remain valid when no packaged asset is declared."""

    try:
        return dict(get_robot_profile(robot_id).metadata)
    except KeyError:
        return {}


def _robot_embodiment_plugin(robot_id: str) -> str | None:
    try:
        return get_robot_profile(robot_id).embodiment_plugin
    except KeyError:
        return None


def _resolve_robot_spawn(robot_id: str, declared: RobotSpawnSpec | None) -> RobotSpawnSpec:
    if declared is not None:
        return declared
    metadata = _robot_metadata(robot_id)
    return RobotSpawnSpec(
        translation_m=metadata.get("default_spawn_translation_m", (0.0, 0.0, 0.0)),
        rotation_rpy_deg=metadata.get("default_spawn_rotation_rpy_deg", (0.0, 0.0, 0.0)),
        asset_uri=metadata.get("scene_asset_uri"),
    )


def _stage_robot_asset(
    output_dir: Path, robot_id: str, declared_uri: str | None
) -> tuple[str | None, str | None]:
    asset_uri = declared_uri or _robot_metadata(robot_id).get("scene_asset_uri")
    if not isinstance(asset_uri, str) or not asset_uri:
        return None, None
    source = Path(os.path.expandvars(asset_uri)).expanduser()
    if not source.is_absolute():
        data_root = Path(os.environ.get("RHG_DATA_ROOT", output_dir.parent))
        source = data_root / source
    source = source.resolve()
    if not source.is_file():
        if os.environ.get("RHG_REQUIRE_ROBOT_ASSET", "0").casefold() in {"1", "true", "yes"}:
            raise FileNotFoundError(f"robot scene asset is missing: {source}")
        return None, str(source)
    destination_root = output_dir / "assets" / "robots" / _usd_identifier(robot_id)
    shutil.copytree(source.parent, destination_root, dirs_exist_ok=True)
    packaged = destination_root / source.name
    return f"../{packaged.relative_to(output_dir).as_posix()}", str(source)


def _usd_identifier(value: str) -> str:
    identifier = re.sub(r"[^A-Za-z0-9_]", "_", value)
    return identifier if not identifier[:1].isdigit() else f"_{identifier}"


def _procedural_layer(entities: list[TaskEntity]) -> str:
    bodies = []
    for raw_entity in entities:
        geometry = raw_entity.attributes["procedural_geometry"]
        if not isinstance(geometry, dict):
            raise ValueError(f"procedural geometry for {raw_entity.entity_id} must be an object")
        collision = bool(geometry.get("collision", False))
        components = geometry.get("components", [])
        if not isinstance(components, list) or not components:
            raise ValueError(f"procedural geometry for {raw_entity.entity_id} needs components")
        children = []
        for index, component in enumerate(components):
            if not isinstance(component, dict) or component.get("shape") != "cube":
                raise ValueError("procedural components currently require shape=cube")
            size = _vector3(component.get("size_m"), "size_m", positive=True)
            translation = _vector3(component.get("translation_m"), "translation_m")
            color = _vector3(component.get("display_color", [0.5, 0.5, 0.5]), "display_color")
            component_name = _usd_identifier(str(component.get("name", f"component_{index}")))
            schema = ' (prepend apiSchemas = ["PhysicsCollisionAPI"])' if collision else ""
            children.append(
                f'            def Cube "{component_name}"{schema} {{\n'
                "                double size = 1\n"
                f"                float3 xformOp:scale = ({size[0]}, {size[1]}, {size[2]})\n"
                "                double3 xformOp:translate = "
                f"({translation[0]}, {translation[1]}, {translation[2]})\n"
                "                uniform token[] xformOpOrder = "
                '["xformOp:translate", "xformOp:scale"]\n'
                "                color3f[] primvars:displayColor = "
                f"[({color[0]}, {color[1]}, {color[2]})]\n"
                "            }"
            )
        bodies.append(
            f'        def Xform "{_usd_identifier(raw_entity.entity_id)}" {{\n'
            + "\n".join(children)
            + "\n        }"
        )
    return (
        '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n'
        'over Xform "World" {\n    over Xform "Entities" {\n' + "\n".join(bodies) + "\n    }\n}\n"
    )


def _vector3(value: object, label: str, *, positive: bool = False) -> tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"procedural component {label} must have three values")
    result = (float(value[0]), float(value[1]), float(value[2]))
    if positive and any(item <= 0 for item in result):
        raise ValueError(f"procedural component {label} must be positive")
    return result
