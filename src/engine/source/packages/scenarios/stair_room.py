from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

from packages.core.files import atomic_write_text
from packages.schemas.models import SceneLayerPlan, SceneManifest, TaskSpec
from packages.usd_composer.composer import LAYER_NAMES


@dataclass(frozen=True)
class StairRoomConfig:
    step_count: int = 18
    riser_height_m: float = 1.0 / 6.0
    tread_depth_m: float = 0.27
    stair_width_m: float = 1.4
    landing_depth_m: float = 1.2
    room_length_m: float = 8.5
    room_width_m: float = 4.8
    wall_height_m: float = 4.5
    visual_theme: str = "modern_warm"

    def validate(self) -> None:
        if not 4 <= self.step_count <= 24:
            raise ValueError("step_count must be between 4 and 24")
        if not 0.1 <= self.riser_height_m <= 0.2:
            raise ValueError("riser_height_m must be between 0.10 and 0.20")
        if not 0.24 <= self.tread_depth_m <= 0.45:
            raise ValueError("tread_depth_m must be between 0.24 and 0.45")
        if self.stair_width_m < 1.2:
            raise ValueError("stair_width_m must be at least 1.2")
        if self.landing_depth_m < 1.2:
            raise ValueError("landing_depth_m must be at least 1.2")
        if self.visual_theme != "modern_warm":
            raise ValueError("visual_theme must be modern_warm")


class StairRoomScenario:
    def __init__(self, config: StairRoomConfig | None = None) -> None:
        self.config = config or StairRoomConfig()
        self.config.validate()

    def build(self, task: TaskSpec, output_dir: Path, robot_id: str) -> SceneManifest:
        if task.task_type != "humanoid_stair_ascent":
            raise ValueError("stair room requires a humanoid_stair_ascent TaskSpec")
        layers_dir = output_dir / "layers"
        manifests_dir = output_dir / "manifests"
        layers_dir.mkdir(parents=True, exist_ok=True)
        manifests_dir.mkdir(parents=True, exist_ok=True)
        layers = {name: f"layers/{name}.usda" for name in LAYER_NAMES}
        for name, relative_path in layers.items():
            if name == "room":
                body = self._room_layer(task.task_id)
            elif name == "task":
                body = self._task_layer(task.task_id)
            elif name == "robot":
                body = self._robot_layer(task.task_id, robot_id)
            elif name == "lighting":
                body = self._lighting_layer(task.task_id)
            else:
                body = self._empty_layer(name, task.task_id, robot_id)
            atomic_write_text(output_dir / relative_path, body)

        sublayers = ",\n        ".join(f"@{uri}@" for uri in layers.values())
        root = (
            '#usda 1.0\n(\n    defaultPrim = "World"\n    metersPerUnit = 1\n'
            f'    subLayers = [\n        {sublayers}\n    ]\n    upAxis = "Z"\n)\n\n'
            'def Xform "World" (\n    customData = {\n'
            '        string robothousegen_scenario = "humanoid_stair_room_v1"\n'
            f'        string robothousegen_task_id = "{task.task_id}"\n'
            "    }\n) {}\n"
        )
        atomic_write_text(output_dir / "root.usda", root)
        digest = hashlib.sha256(task.model_dump_json().encode())
        digest.update(root.encode())
        for name in LAYER_NAMES:
            digest.update((output_dir / layers[name]).read_bytes())
        manifest = SceneManifest(
            scene_id=f"stair-room-{task.task_id.removeprefix('task-')}",
            task_id=task.task_id,
            random_seed=task.random_seed,
            layer_plan=SceneLayerPlan(layers=layers),
            entity_prim_paths={
                "staircase": "/World/Staircase",
                "start_region": "/World/TaskRegions/StartRegion",
                "goal_region": "/World/TaskRegions/GoalRegion",
            },
            robot_prim_path="/World/RobotSpawnStub",
            source_checkpoints={
                "generator": "StairRoomScenario/1.1",
                "robot_profile": robot_id,
            },
            content_hash=digest.hexdigest(),
        )
        atomic_write_text(
            manifests_dir / "scene.json",
            json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True),
        )
        atomic_write_text(
            manifests_dir / "stair_config.json",
            json.dumps(self.config.__dict__, indent=2, sort_keys=True),
        )
        return manifest

    def _room_layer(self, task_id: str) -> str:
        config = self.config
        lines = [
            "#usda 1.0",
            '(\n    metersPerUnit = 1\n    upAxis = "Z"\n)',
            'over Xform "World" {',
            '    def PhysicsScene "PhysicsScene" {',
            "        vector3f physics:gravityDirection = (0, 0, -1)",
            "        float physics:gravityMagnitude = 9.81",
            "    }",
            self._cube(
                "Floor",
                (0.0, 0.0, -0.05),
                (config.room_length_m, config.room_width_m, 0.1),
                collision=True,
                color=(0.12, 0.14, 0.15),
            ),
            self._material_library(),
            self._cube(
                "WallLeft",
                (0.0, config.room_width_m / 2, config.wall_height_m / 2),
                (config.room_length_m, 0.1, config.wall_height_m),
                collision=True,
                color=(0.72, 0.7, 0.66),
            ),
            self._cube(
                "WallRight",
                (0.0, -config.room_width_m / 2, config.wall_height_m / 2),
                (config.room_length_m, 0.1, config.wall_height_m),
                collision=True,
                color=(0.72, 0.7, 0.66),
            ),
            self._cube(
                "WallBack",
                (config.room_length_m / 2, 0.0, config.wall_height_m / 2),
                (0.1, config.room_width_m, config.wall_height_m),
                collision=True,
                color=(0.72, 0.7, 0.66),
            ),
            self._cube(
                "BaseboardLeft",
                (0.0, config.room_width_m / 2 - 0.07, 0.09),
                (config.room_length_m, 0.06, 0.18),
                collision=False,
                color=(0.08, 0.09, 0.1),
            ),
            self._cube(
                "BaseboardRight",
                (0.0, -config.room_width_m / 2 + 0.07, 0.09),
                (config.room_length_m, 0.06, 0.18),
                collision=False,
                color=(0.08, 0.09, 0.1),
            ),
            self._physics_probe(),
            '    def Xform "Staircase" (',
            f'        customData = {{ string robothousegen_task_id = "{task_id}" }}',
            "    ) {",
        ]
        run = config.step_count * config.tread_depth_m
        start_x = -run / 2
        for index in range(1, config.step_count + 1):
            height = index * config.riser_height_m
            x = start_x + (index - 0.5) * config.tread_depth_m
            lines.append(
                self._cube(
                    f"Step_{index:02d}",
                    (x, 0.0, height / 2),
                    (config.tread_depth_m, config.stair_width_m, height),
                    collision=True,
                    color=(0.42, 0.34, 0.25),
                    indent="        ",
                )
            )
            lines.append(
                self._cube(
                    f"TreadCap_{index:02d}",
                    (x, 0.0, height + 0.012),
                    (config.tread_depth_m + 0.015, config.stair_width_m, 0.024),
                    collision=False,
                    color=(0.52, 0.27, 0.11),
                    indent="        ",
                )
            )
        top_height = config.step_count * config.riser_height_m
        landing_x = run / 2 + config.landing_depth_m / 2
        lines.extend(
            [
                self._cube(
                    "Landing",
                    (landing_x, 0.0, top_height / 2),
                    (config.landing_depth_m, config.stair_width_m, top_height),
                    collision=True,
                    color=(0.42, 0.34, 0.25),
                    indent="        ",
                ),
                self._cube(
                    "LandingCap",
                    (landing_x, 0.0, top_height + 0.012),
                    (config.landing_depth_m, config.stair_width_m, 0.024),
                    collision=False,
                    color=(0.52, 0.27, 0.11),
                    indent="        ",
                ),
                *self._rail_geometry(start_x, run, top_height),
                "    }",
                "}",
            ]
        )
        return "\n".join(lines) + "\n"

    def _rail_geometry(self, start_x: float, run: float, top_height: float) -> list[str]:
        config = self.config
        lines: list[str] = []
        for side, y in (
            ("Left", config.stair_width_m / 2 + 0.04),
            ("Right", -config.stair_width_m / 2 - 0.04),
        ):
            for index in range(config.step_count + 1):
                x = start_x + index * config.tread_depth_m
                z = min((index + 1) * config.riser_height_m, top_height)
                lines.append(
                    self._cube(
                        f"RailPost{side}_{index:02d}",
                        (x, y, z + 0.48),
                        (0.045, 0.045, 0.96),
                        collision=False,
                        color=(0.07, 0.08, 0.09),
                        indent="        ",
                    )
                )
            slope_length = (run * run + top_height * top_height) ** 0.5
            angle = -math.degrees(math.atan2(top_height, run))
            lines.append(
                self._cube(
                    f"Handrail{side}",
                    (start_x + run / 2, y, top_height / 2 + 1.0),
                    (slope_length + 0.15, 0.07, 0.07),
                    collision=False,
                    color=(0.04, 0.05, 0.055),
                    indent="        ",
                    rotate_y=angle,
                )
            )
        return lines

    def _task_layer(self, task_id: str) -> str:
        config = self.config
        run = config.step_count * config.tread_depth_m
        top_height = config.step_count * config.riser_height_m
        start_x = -run / 2 - 0.8
        goal_x = run / 2 + config.landing_depth_m / 2
        return (
            "\n".join(
                [
                    "#usda 1.0",
                    '(\n    metersPerUnit = 1\n    upAxis = "Z"\n)',
                    'over Xform "World" {',
                    '    def Xform "TaskRegions" {',
                    self._cube(
                        "StartRegion",
                        (start_x, 0.0, 0.01),
                        (1.2, 1.2, 0.02),
                        collision=False,
                        color=(0.15, 0.35, 0.8),
                        opacity=0.45,
                        indent="        ",
                    ),
                    self._cube(
                        "GoalRegion",
                        (goal_x, 0.0, top_height + 0.01),
                        (1.0, 1.2, 0.02),
                        collision=False,
                        color=(0.1, 0.75, 0.3),
                        opacity=0.55,
                        indent="        ",
                    ),
                    "    }",
                    "}",
                ]
            )
            + "\n"
        )

    def _robot_layer(self, task_id: str, robot_id: str) -> str:
        run = self.config.step_count * self.config.tread_depth_m
        x = -run / 2 - 0.8
        return (
            '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n'
            'over Xform "World" {\n'
            '    def Xform "RobotSpawnStub" (\n'
            "        customData = {\n"
            f'            string robothousegen_robot_id = "{robot_id}"\n'
            f'            string robothousegen_task_id = "{task_id}"\n'
            "        }\n"
            "    ) {\n"
            f"        double3 xformOp:translate = ({x:.6f}, 0, 0)\n"
            '        uniform token[] xformOpOrder = ["xformOp:translate"]\n'
            f"{self._robot_cube('RobotTorso', (0, 0, 1.15), (0.34, 0.22, 0.48))}\n"
            f"{self._robot_cube('RobotPelvis', (0, 0, 0.84), (0.3, 0.2, 0.18))}\n"
            f"{self._robot_cube('RobotHead', (0, 0, 1.52), (0.22, 0.2, 0.22))}\n"
            f"{self._robot_cube('RobotArmLeft', (0, 0.26, 1.08), (0.13, 0.13, 0.55))}\n"
            f"{self._robot_cube('RobotArmRight', (0, -0.26, 1.08), (0.13, 0.13, 0.55))}\n"
            f"{self._robot_cube('RobotLegLeft', (0, 0.12, 0.43), (0.15, 0.15, 0.68))}\n"
            f"{self._robot_cube('RobotLegRight', (0, -0.12, 0.43), (0.15, 0.15, 0.68))}\n"
            f"{self._robot_cube('RobotFootLeft', (0.08, 0.12, 0.08), (0.32, 0.16, 0.12))}\n"
            f"{self._robot_cube('RobotFootRight', (0.08, -0.12, 0.08), (0.32, 0.16, 0.12))}\n"
            "    }\n"
            "}\n"
        )

    @staticmethod
    def _robot_cube(
        name: str,
        translate: tuple[float, float, float],
        dimensions: tuple[float, float, float],
    ) -> str:
        tx, ty, tz = translate
        sx, sy, sz = (value / 2 for value in dimensions)
        return (
            f'        def Cube "{name}" {{\n'
            "            color3f[] primvars:displayColor = [(0.68, 0.035, 0.025)]\n"
            "            rel material:binding = </World/Looks/RobotRed>\n"
            f"            double3 xformOp:scale = ({sx:.6f}, {sy:.6f}, {sz:.6f})\n"
            f"            double3 xformOp:translate = ({tx:.6f}, {ty:.6f}, {tz:.6f})\n"
            '            uniform token[] xformOpOrder = ["xformOp:translate", '
            '"xformOp:scale"]\n'
            "        }"
        )

    @staticmethod
    def _lighting_layer(task_id: str) -> str:
        return (
            '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n'
            'over Xform "World" {\n'
            '    def DomeLight "RoomLight" {\n'
            "        float inputs:intensity = 700\n"
            "        color3f inputs:color = (0.92, 0.95, 1.0)\n"
            "    }\n"
            "}\n"
        )

    @staticmethod
    def _empty_layer(name: str, task_id: str, robot_id: str) -> str:
        return (
            '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n'
            "    customLayerData = {\n"
            f'        string robothousegen_layer_role = "{name}"\n'
            f'        string robothousegen_robot_id = "{robot_id}"\n'
            f'        string robothousegen_task_id = "{task_id}"\n'
            "    }\n)\n"
        )

    @staticmethod
    def _cube(
        name: str,
        translate: tuple[float, float, float],
        dimensions: tuple[float, float, float],
        *,
        collision: bool,
        color: tuple[float, float, float],
        opacity: float = 1.0,
        indent: str = "    ",
        rotate_y: float | None = None,
    ) -> str:
        schemas = ' (prepend apiSchemas = ["PhysicsCollisionAPI"])' if collision else ""
        tx, ty, tz = translate
        sx, sy, sz = (value / 2 for value in dimensions)
        rotate = (
            f"{indent}    double xformOp:rotateY = {rotate_y:.6f}\n" if rotate_y is not None else ""
        )
        order = (
            '["xformOp:translate", "xformOp:rotateY", "xformOp:scale"]'
            if rotate_y is not None
            else '["xformOp:translate", "xformOp:scale"]'
        )
        material = StairRoomScenario._material_for_prim(name)
        return (
            f'{indent}def Cube "{name}"{schemas} {{\n'
            f"{indent}    color3f[] primvars:displayColor = [{color}]\n"
            f"{indent}    float[] primvars:displayOpacity = [{opacity}]\n"
            f"{indent}    rel material:binding = </World/Looks/{material}>\n"
            f"{indent}    double3 xformOp:scale = ({sx:.6f}, {sy:.6f}, {sz:.6f})\n"
            f"{indent}    double3 xformOp:translate = ({tx:.6f}, {ty:.6f}, {tz:.6f})\n"
            f"{rotate}"
            f"{indent}    uniform token[] xformOpOrder = {order}\n"
            f"{indent}}}"
        )

    @staticmethod
    def _material_for_prim(name: str) -> str:
        if name == "Floor":
            return "Floor"
        if name.startswith("Wall"):
            return "Wall"
        if name.startswith(("TreadCap", "LandingCap")):
            return "WoodTread"
        if name.startswith(("Step_", "Landing")):
            return "StairBody"
        if name.startswith(("RailPost", "Handrail", "Baseboard")):
            return "Metal"
        if name == "StartRegion":
            return "StartRegion"
        if name == "GoalRegion":
            return "GoalRegion"
        return "Neutral"

    @staticmethod
    def _material_library() -> str:
        definitions = (
            ("Floor", (0.055, 0.065, 0.07), 0.72, 0.0, 1.0),
            ("Wall", (0.52, 0.46, 0.38), 0.82, 0.0, 1.0),
            ("StairBody", (0.10, 0.115, 0.13), 0.68, 0.0, 1.0),
            ("WoodTread", (0.43, 0.16, 0.045), 0.34, 0.0, 1.0),
            ("Metal", (0.025, 0.03, 0.035), 0.22, 0.82, 1.0),
            ("StartRegion", (0.025, 0.18, 0.8), 0.36, 0.0, 0.42),
            ("GoalRegion", (0.02, 0.8, 0.18), 0.30, 0.0, 0.50),
            ("RobotRed", (0.70, 0.025, 0.02), 0.28, 0.30, 1.0),
            ("Neutral", (0.22, 0.24, 0.26), 0.55, 0.0, 1.0),
        )
        lines = ['    def Scope "Looks" {']
        for name, color, roughness, metallic, opacity in definitions:
            lines.extend(
                [
                    f'        def Material "{name}" {{',
                    "            token outputs:surface.connect = "
                    f"</World/Looks/{name}/PreviewSurface.outputs:surface>",
                    '            def Shader "PreviewSurface" {',
                    '                uniform token info:id = "UsdPreviewSurface"',
                    f"                color3f inputs:diffuseColor = {color}",
                    f"                float inputs:roughness = {roughness}",
                    f"                float inputs:metallic = {metallic}",
                    f"                float inputs:opacity = {opacity}",
                    "                token outputs:surface",
                    "            }",
                    "        }",
                ]
            )
        lines.append("    }")
        return "\n".join(lines)

    @staticmethod
    def _physics_probe() -> str:
        return (
            '    def Cube "ValidationProbe" (\n'
            '        prepend apiSchemas = ["PhysicsCollisionAPI", "PhysicsRigidBodyAPI", '
            '"PhysicsMassAPI"]\n'
            "    ) {\n"
            "        float physics:mass = 1\n"
            "        color3f[] primvars:displayColor = [(0.95, 0.75, 0.1)]\n"
            "        rel material:binding = </World/Looks/Neutral>\n"
            "        double3 xformOp:scale = (0.1, 0.1, 0.1)\n"
            "        double3 xformOp:translate = (-3, 1.5, 1)\n"
            '        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]\n'
            "    }"
        )
