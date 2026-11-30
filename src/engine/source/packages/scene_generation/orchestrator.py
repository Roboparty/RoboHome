from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from enum import StrEnum
from pathlib import Path

from packages.adapters.embodiedgen import EmbodiedGenAdapter, EmbodiedGenSettings
from packages.adapters.scenesmith import SceneSmithAdapter, SceneSmithSettings
from packages.core.files import atomic_write_text
from packages.scenarios.router import build_scene_for_task
from packages.scene_generation.compiler import SceneRequestCompiler
from packages.scene_generation.design_contract import verify_case_design_contract
from packages.scene_generation.metric_layout import load_metric_layout_spec_from_contract
from packages.schemas.models import RobotSpawnSpec, SceneLayerPlan, SceneManifest, TaskSpec
from packages.usd_composer.composer import LAYER_NAMES


def _resolve_blender_executable() -> str:
    for variable in ("BLENDER_BIN", "BLENDER"):
        if configured := os.environ.get(variable):
            return configured
    if command := os.environ.get("SCENESMITH_COMMAND"):
        tokens = shlex.split(command)
        if "--blender" in tokens:
            index = tokens.index("--blender") + 1
            if index < len(tokens):
                return tokens[index]
    if data_root := os.environ.get("RHG_DATA_ROOT"):
        bundled = Path(data_root) / "tools" / "blender-4.3.2-linux-x64" / "blender"
        if bundled.is_file():
            return str(bundled)
    return shutil.which("blender") or "blender"


class GenerationBackend(StrEnum):
    AUTO = "auto"
    METRIC_V2 = "metric_v2"
    DETERMINISTIC = "deterministic"
    SCENESMITH = "scenesmith"

    @property
    def resolved(self) -> GenerationBackend:
        # ``auto`` is accepted only for backward-compatible inputs.  Resolution
        # happens once, before work starts, and never depends on a provider
        # failure.  Metric V2 is the production default.
        return GenerationBackend.METRIC_V2 if self is GenerationBackend.AUTO else self

    @property
    def is_metric(self) -> bool:
        return self.resolved in {
            GenerationBackend.METRIC_V2,
            GenerationBackend.DETERMINISTIC,
        }


class SceneGenerationOrchestrator:
    def __init__(
        self,
        backend: GenerationBackend = GenerationBackend.METRIC_V2,
        *,
        scenesmith: SceneSmithAdapter | None = None,
        embodiedgen: EmbodiedGenAdapter | None = None,
    ) -> None:
        self.backend = backend
        self.scenesmith = scenesmith
        self.embodiedgen = embodiedgen

    @classmethod
    def from_env(cls) -> SceneGenerationOrchestrator:
        backend = GenerationBackend(os.environ.get("RHG_SCENE_BACKEND", "metric_v2"))
        settings = SceneSmithSettings.from_env()
        adapter = SceneSmithAdapter() if settings.command else None
        embodiedgen_settings = EmbodiedGenSettings.from_env()
        embodiedgen = EmbodiedGenAdapter() if embodiedgen_settings.command else None
        return cls(backend, scenesmith=adapter, embodiedgen=embodiedgen)

    def build(
        self,
        task: TaskSpec,
        output_dir: Path,
        robot_id: str,
        robot_spawn: RobotSpawnSpec | None = None,
    ) -> SceneManifest:
        selected = self.backend.resolved
        if selected in {GenerationBackend.METRIC_V2, GenerationBackend.DETERMINISTIC}:
            return build_scene_for_task(task, output_dir, robot_id, robot_spawn=robot_spawn)
        raise RuntimeError(
            "SceneSmith geometry generation is disabled: generate locked geometry with "
            "metric_v2, then invoke the scenesmith_visual provider on visual layers only"
        )

    def _build_scenesmith(
        self,
        task: TaskSpec,
        output_dir: Path,
        robot_id: str,
        robot_spawn: RobotSpawnSpec | None,
    ) -> SceneManifest:
        if self.scenesmith is None:
            raise RuntimeError("SceneSmith adapter is not configured")
        contract_value = os.environ.get("RHG_CASE_DESIGN_CONTRACT")
        if contract_value:
            contract_path = Path(contract_value).resolve()
            contract, _graph, _analysis = verify_case_design_contract(
                contract_path,
                prompt=task.natural_language,
                task=task.model_dump(mode="json"),
            )
            metric_layout = load_metric_layout_spec_from_contract(contract_path, contract)
            if metric_layout is not None:
                from packages.usd_composer.composer import _resolve_robot_spawn

                resolved_spawn = _resolve_robot_spawn(robot_id, robot_spawn)
                robot_spawn = resolved_spawn.model_copy(
                    update={
                        "translation_m": (
                            float(metric_layout.robot_start_xy_m[0]),
                            float(metric_layout.robot_start_xy_m[1]),
                            float(resolved_spawn.translation_m[2]),
                        )
                    }
                )
        base = build_scene_for_task(task, output_dir, robot_id, robot_spawn=robot_spawn)
        request = SceneRequestCompiler().compile(task)
        embodiedgen_context: dict[str, object] | None = None
        if self.embodiedgen is not None:
            embodiedgen_manifest_path = self.embodiedgen.compile(task, output_dir / "embodiedgen")
            embodiedgen_context = json.loads(embodiedgen_manifest_path.read_text(encoding="utf-8"))
        repair_plan: dict[str, object] | None = None
        if raw_repair_plan := os.environ.get("RHG_REPAIR_PLAN"):
            parsed_repair_plan = json.loads(raw_repair_plan)
            if not isinstance(parsed_repair_plan, dict):
                raise ValueError("RHG_REPAIR_PLAN must contain a JSON object")
            repair_plan = parsed_repair_plan
        stage_dir = output_dir / "scenesmith"
        external_bindings = {
            entity.entity_id: base.entity_prim_paths[entity.entity_id]
            for entity in task.entities
            if (
                "procedural_geometry" in entity.attributes
                or entity.attributes.get("scene_generation") == "external"
                or (
                    entity.role not in {"REGION", "ROBOT"}
                    and not base.entity_prim_paths[entity.entity_id].startswith("/World/Entities/")
                )
            )
        }
        stage_manifest_path = self.scenesmith.author(
            request,
            stage_dir,
            context={
                "task": task.model_dump(mode="json"),
                "robot_id": robot_id,
                "robot_spawn": (
                    robot_spawn.model_dump(mode="json") if robot_spawn is not None else None
                ),
                "embodiedgen": embodiedgen_context,
                "external_entity_bindings": external_bindings,
                "repair_plan": repair_plan,
            },
        )
        stage_manifest = json.loads(stage_manifest_path.read_text(encoding="utf-8"))
        if stage_manifest.get("status") != "complete":
            raise RuntimeError("SceneSmith stage did not report complete status")
        generated_usd = Path(str(stage_manifest.get("root_usd", "")))
        if not generated_usd.is_absolute():
            generated_usd = stage_dir / generated_usd
        if not generated_usd.is_file():
            raise RuntimeError(f"SceneSmith root USD is missing: {generated_usd}")
        object_bindings = stage_manifest.get("object_bindings")
        dropped_optional = set(stage_manifest.get("dropped_optional_entities") or {})
        expected = {item.name for item in request.objects} - dropped_optional
        if not isinstance(object_bindings, dict) or expected - set(object_bindings):
            raise RuntimeError("SceneSmith did not bind every requested task entity")

        self._place_robot_in_scenesmith_room(
            task=task,
            output_dir=output_dir,
            stage_dir=stage_dir,
            stage_manifest=stage_manifest,
            robot_id=robot_id,
            declared_spawn=robot_spawn,
        )

        furniture_layer = output_dir / base.layer_plan.layers["furniture"]
        generated_uri = os.path.relpath(generated_usd, start=furniture_layer.parent)
        atomic_write_text(
            furniture_layer,
            '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n'
            'over Xform "World" {\n'
            '    def Xform "SceneSmithGenerated" (\n'
            f"        prepend references = @{generated_uri}@\n"
            "    ) {}\n}\n",
        )
        semantics = output_dir / base.layer_plan.layers["semantics"]
        atomic_write_text(semantics, self._semantics_layer(task, object_bindings))
        composed_robot_report = self._validate_composed_robot_placement(output_dir)
        digest = hashlib.sha256()
        digest.update(task.model_dump_json().encode())
        digest.update(stage_manifest_path.read_bytes())
        digest.update(generated_usd.read_bytes())
        generated_paths = stage_manifest.get("entity_prim_paths")
        if generated_paths is None:
            generated_paths = {}
        elif not isinstance(generated_paths, dict) or expected - set(generated_paths):
            raise RuntimeError("SceneSmith did not bind task entities to exported USD prims")
        entity_prim_paths = {**base.entity_prim_paths, **generated_paths}
        manifest = SceneManifest(
            scene_id=f"scenesmith-{task.task_id.removeprefix('task-')}",
            task_id=task.task_id,
            random_seed=task.random_seed,
            layer_plan=SceneLayerPlan(layers={name: f"layers/{name}.usda" for name in LAYER_NAMES}),
            entity_prim_paths=entity_prim_paths,
            robot_prim_path=base.robot_prim_path,
            source_checkpoints={
                "generator": "SceneSmithAdapter/1.0",
                "base_generator": base.source_checkpoints.get("generator", "USDComposer"),
                "scenesmith_commit": str(stage_manifest.get("scenesmith_commit", "unknown")),
                "stage_manifest": stage_manifest_path.relative_to(output_dir).as_posix(),
                "robot_profile": robot_id,
                **(
                    {
                        "robot_composed_validation": composed_robot_report.relative_to(
                            output_dir
                        ).as_posix()
                    }
                    if composed_robot_report is not None
                    else {}
                ),
            },
            content_hash=digest.hexdigest(),
        )
        manifests_dir = output_dir / "manifests"
        scene_manifest_path = manifests_dir / "scene.json"
        task_manifest_path = manifests_dir / "task.json"
        atomic_write_text(task_manifest_path, task.model_dump_json(indent=2) + "\n")
        atomic_write_text(
            scene_manifest_path,
            json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        )
        material_report = self._author_and_validate_pbr(
            output_dir=output_dir,
            task_manifest_path=task_manifest_path,
            scene_manifest_path=scene_manifest_path,
        )
        if material_report is not None:
            digest.update(material_report.read_bytes())
            digest.update((output_dir / "layers" / "materials.usda").read_bytes())
            checkpoints = dict(manifest.source_checkpoints)
            checkpoints["material_validation"] = material_report.relative_to(output_dir).as_posix()
            manifest = manifest.model_copy(
                update={
                    "content_hash": digest.hexdigest(),
                    "source_checkpoints": checkpoints,
                }
            )
            atomic_write_text(
                scene_manifest_path,
                json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
            )
        # SceneSmith's internal global critic intentionally runs before the outer
        # benchmark layers exist.  Render a second release-grade evidence set from
        # the fully composed root so the robot, task semantics, and PBR opinions
        # are all visible to the Supervisor release critic.
        stage_manifest = self._render_composed_critic_views(
            output_dir, stage_dir, stage_manifest_path, stage_manifest
        )
        return manifest

    @staticmethod
    def _validate_composed_robot_placement(output_dir: Path) -> Path | None:
        usd_python = os.environ.get("RHG_USD_PYTHON")
        required = os.environ.get(
            "RHG_REQUIRE_COMPOSED_ROBOT_VALIDATION", "1" if usd_python else "0"
        ).casefold() in {"1", "true", "yes"}
        if not usd_python:
            if required:
                raise RuntimeError(
                    "composed robot placement validation requires RHG_USD_PYTHON"
                )
            return None
        placement_audit = output_dir / "manifests" / "robot_placement_validation.json"
        if not placement_audit.is_file():
            if required:
                raise RuntimeError(f"robot placement audit is missing: {placement_audit}")
            return None
        report = output_dir / "manifests" / "robot_composed_placement_validation.json"
        command = [
            usd_python,
            str(
                Path(__file__).resolve().parents[2]
                / "scripts"
                / "validate_composed_robot_placement.py"
            ),
            str(output_dir / "root.usda"),
            str(placement_audit),
            str(report),
        ]
        started = time.perf_counter()
        result = subprocess.run(
            command,
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            timeout=int(os.environ.get("RHG_COMPOSED_ROBOT_VALIDATION_TIMEOUT_S", "180")),
            check=False,
        )
        log_path = output_dir / "manifests" / "robot_composed_placement_validation.log.json"
        atomic_write_text(
            log_path,
            json.dumps(
                {
                    "schema_version": "1.0",
                    "command": command,
                    "duration_s": round(time.perf_counter() - started, 3),
                    "returncode": result.returncode,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "report": report.relative_to(output_dir).as_posix(),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
        if result.returncode != 0 or not report.is_file():
            raise RuntimeError(
                "composed robot placement validation failed "
                f"(returncode={result.returncode}, log={log_path})"
            )
        payload = json.loads(report.read_text(encoding="utf-8"))
        if payload.get("passed") is not True:
            raise RuntimeError(f"composed robot placement validation failed: {report}")
        return report

    @staticmethod
    def _render_composed_critic_views(
        output_dir: Path,
        stage_dir: Path,
        stage_manifest_path: Path,
        stage_manifest: dict[str, object],
    ) -> dict[str, object]:
        configured = os.environ.get("RHG_COMPOSED_CRITIC_VIEWS")
        enabled = (
            configured.casefold() in {"1", "true", "yes"}
            if configured is not None
            else os.environ.get("RHG_COMPOSED_PREVIEW", "0").casefold()
            in {"1", "true", "yes"}
        )
        if not enabled:
            return stage_manifest

        started = time.perf_counter()
        views_dir = stage_dir / "final_composed_critic_views"
        views_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = views_dir / "manifest.json"
        renderer = (
            Path(__file__).resolve().parents[2]
            / "scripts"
            / "blender_render_global_critic_views.py"
        )
        command = [
            _resolve_blender_executable(),
            "--background",
            "--threads",
            os.environ.get("RHG_CRITIC_RENDER_THREADS", "8"),
            "--python",
            str(renderer),
            "--",
            str(output_dir / "root.usda"),
            str(views_dir),
            str(manifest_path),
        ]
        run_env = os.environ.copy()
        # Blender 4.3 can segfault while resolving material bindings across the
        # composed root's SceneSmith and robot layers. The evidence renderer
        # imports those two immutable assets separately and applies the packaged
        # robot transform, preserving native scene materials and formal USD.
        run_env["RHG_CRITIC_SPLIT_COMPOSED_IMPORT"] = "1"
        if data_root := os.environ.get("RHG_DATA_ROOT"):
            runtime_libs = Path(data_root) / "tools" / "runtime-libs"
            if runtime_libs.is_dir():
                current = run_env.get("LD_LIBRARY_PATH", "")
                run_env["LD_LIBRARY_PATH"] = str(runtime_libs) + (f":{current}" if current else "")
        maximum_sigsegv_retries = int(
            os.environ.get("RHG_COMPOSED_CRITIC_SIGSEGV_RETRIES", "1")
        )
        attempts: list[dict[str, object]] = []
        while True:
            result = subprocess.run(
                command,
                cwd=Path(__file__).resolve().parents[2],
                env=run_env,
                capture_output=True,
                text=True,
                timeout=int(os.environ.get("RHG_COMPOSED_CRITIC_TIMEOUT_S", "1800")),
                check=False,
            )
            attempts.append(
                {
                    "attempt": len(attempts) + 1,
                    "returncode": result.returncode,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "manifest_exists": manifest_path.is_file(),
                }
            )
            retryable_sigsegv = (
                result.returncode == -11
                and not manifest_path.is_file()
                and len(attempts) <= maximum_sigsegv_retries
            )
            if not retryable_sigsegv:
                break
            failed_views_dir = stage_dir / (
                f"final_composed_critic_views.failed-sigsegv-{len(attempts)}"
            )
            suffix = 1
            while failed_views_dir.exists():
                suffix += 1
                failed_views_dir = stage_dir / (
                    "final_composed_critic_views.failed-sigsegv-"
                    f"{len(attempts)}-{suffix}"
                )
            views_dir.rename(failed_views_dir)
            views_dir.mkdir(parents=True, exist_ok=False)
        log_path = stage_dir / "composed_critic_views.log"
        atomic_write_text(
            log_path,
            json.dumps(
                {
                    "schema_version": "1.0",
                    "command": command,
                    "returncode": result.returncode,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "manifest_exists": manifest_path.is_file(),
                    "attempts": attempts,
                    "sigsegv_retries": len(attempts) - 1,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
        if result.returncode or not manifest_path.is_file():
            raise RuntimeError(
                "composed critic view render failed "
                f"(returncode={result.returncode}, log={log_path})"
            )
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        audit = payload.get("robot_visual_audit") or {}
        views = payload.get("views") or {}
        if (
            not isinstance(audit, dict)
            or audit.get("passed") is not True
            or not isinstance(views, dict)
            or "robot_access" not in views
        ):
            raise RuntimeError(f"composed critic robot visibility failed: {manifest_path}")
        duration = round(time.perf_counter() - started, 3)
        updated = {
            **stage_manifest,
            "composed_critic_views_manifest": manifest_path.relative_to(stage_dir).as_posix(),
            "composed_critic_views_source_usd": "../root.usda",
            "composed_critic_views_duration_s": duration,
            "composed_critic_views_log": log_path.name,
        }
        atomic_write_text(stage_manifest_path, json.dumps(updated, indent=2, sort_keys=True) + "\n")
        timing_path = stage_dir / "timing.json"
        if timing_path.is_file():
            timing = json.loads(timing_path.read_text(encoding="utf-8"))
            timing["composed_critic_views"] = {
                "duration_s": duration,
                "source_usd": "../root.usda",
                "manifest": manifest_path.relative_to(stage_dir).as_posix(),
            }
            atomic_write_text(timing_path, json.dumps(timing, indent=2, sort_keys=True) + "\n")
        return updated

    @staticmethod
    def _author_and_validate_pbr(
        *,
        output_dir: Path,
        task_manifest_path: Path,
        scene_manifest_path: Path,
    ) -> Path | None:
        policy = os.environ.get("RHG_PBR_POLICY")
        enabled = bool(policy) or os.environ.get("RHG_ENABLE_PBR", "0").casefold() in {
            "1",
            "true",
            "yes",
        }
        if not enabled:
            return None

        project_root = Path(__file__).resolve().parents[2]
        report_path = output_dir / "manifests" / "material_validation.json"
        log_path = output_dir / "manifests" / "material_authoring.log.json"
        usd_python = (
            os.environ.get("RHG_PBR_PYTHON")
            or os.environ.get("RHG_USD_PYTHON")
            or sys.executable
        )
        command = [
            usd_python,
            str(project_root / "scripts" / "author_pbr.py"),
            "--root-usd",
            str(output_dir / "root.usda"),
            "--task-manifest",
            str(task_manifest_path),
            "--scene-manifest",
            str(scene_manifest_path),
            "--report",
            str(report_path),
        ]
        if policy:
            command.extend(["--policy", policy])
        started = time.perf_counter()
        result = subprocess.run(
            command,
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=int(os.environ.get("RHG_PBR_TIMEOUT_S", "900")),
            check=False,
        )
        atomic_write_text(
            log_path,
            json.dumps(
                {
                    "schema_version": "1.0",
                    "command": command,
                    "duration_s": round(time.perf_counter() - started, 3),
                    "returncode": result.returncode,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "report": report_path.relative_to(output_dir).as_posix(),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
        if result.returncode != 0 or not report_path.is_file():
            raise RuntimeError(
                "PBR authoring failed "
                f"(returncode={result.returncode}, log={log_path})"
            )
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if report.get("passed") is not True:
            raise RuntimeError(f"PBR validation failed: {report_path}")
        return report_path

    @staticmethod
    def _place_robot_in_scenesmith_room(
        *,
        task: TaskSpec,
        output_dir: Path,
        stage_dir: Path,
        stage_manifest: dict[str, object],
        robot_id: str,
        declared_spawn: RobotSpawnSpec | None,
    ) -> None:
        """Resolve the public room-centred spawn against exported room geometry.

        Current SceneSmith stages use a room-centred frame, while some legacy workers
        described rooms from their southwest corner.  The scene-state floor bounds are
        authoritative when present; assuming either convention from dimensions alone
        can produce a placement audit that passes even though the robot crosses a wall.
        """

        lock = task.metadata.get("asset_lock") or {}
        if not isinstance(lock, dict):
            lock = {}
        frame = str(lock.get("robot_spawn_frame") or "room_center_local")
        if frame not in {"room_center_local", "world"}:
            raise ValueError(f"unsupported robot_spawn_frame: {frame}")

        room: dict[str, object] | None = None
        geometry_bounds: tuple[float, float, float, float] | None = None
        floor_z: float | None = None
        scene_objects: list[dict[str, object]] = []
        house_state_ref = stage_manifest.get("house_state")
        if isinstance(house_state_ref, str):
            house_state_path = Path(house_state_ref)
            if not house_state_path.is_absolute():
                house_state_path = stage_dir / house_state_path
            if house_state_path.is_file():
                house_state = json.loads(house_state_path.read_text(encoding="utf-8"))
                # Current SceneSmith snapshots wrap each room state under
                # ``rooms[room_id]``; older checkpoints expose room_geometry and
                # objects at the top level. Normalize the single-room form so
                # robot clearance/source-facing checks see the authored support.
                nested_rooms = house_state.get("rooms")
                if (
                    not house_state.get("objects")
                    and isinstance(nested_rooms, dict)
                    and len(nested_rooms) == 1
                ):
                    nested_room = next(iter(nested_rooms.values()))
                    if isinstance(nested_room, dict):
                        house_state = nested_room
                raw_objects = house_state.get("objects") or []
                if isinstance(raw_objects, dict):
                    scene_objects = [
                        value for value in raw_objects.values() if isinstance(value, dict)
                    ]
                elif isinstance(raw_objects, list):
                    scene_objects = [value for value in raw_objects if isinstance(value, dict)]
                room_geometry = house_state.get("room_geometry")
                if isinstance(room_geometry, dict):
                    floor = room_geometry.get("floor")
                    if isinstance(floor, dict):
                        bbox_min = floor.get("bbox_min")
                        bbox_max = floor.get("bbox_max")
                        transform = floor.get("transform") or {}
                        translation = (
                            transform.get("translation")
                            if isinstance(transform, dict)
                            else None
                        )
                        if (
                            isinstance(bbox_min, (list, tuple))
                            and isinstance(bbox_max, (list, tuple))
                            and len(bbox_min) >= 2
                            and len(bbox_max) >= 2
                        ):
                            tx = (
                                float(translation[0])
                                if isinstance(translation, (list, tuple))
                                and len(translation) >= 2
                                else 0.0
                            )
                            ty = (
                                float(translation[1])
                                if isinstance(translation, (list, tuple))
                                and len(translation) >= 2
                                else 0.0
                            )
                            geometry_bounds = (
                                float(bbox_min[0]) + tx,
                                float(bbox_min[1]) + ty,
                                float(bbox_max[0]) + tx,
                                float(bbox_max[1]) + ty,
                            )
                            tz = (
                                float(translation[2])
                                if isinstance(translation, (list, tuple))
                                and len(translation) >= 3
                                else 0.0
                            )
                            floor_z = (
                                float(bbox_max[2]) + tz
                                if len(bbox_max) >= 3
                                else tz
                            )
                rooms = house_state.get("rooms") or []
                if isinstance(rooms, list) and len(rooms) == 1 and isinstance(rooms[0], dict):
                    room = rooms[0]

        dimensions = lock.get("room_dimensions_m")
        bounds_source: str
        if geometry_bounds is not None:
            bounds = geometry_bounds
            length = bounds[2] - bounds[0]
            width = bounds[3] - bounds[1]
            origin_x, origin_y = bounds[0], bounds[1]
            bounds_source = "scene_state.room_geometry.floor"
        elif room is not None:
            length = float(room.get("length", 0.0))
            width = float(room.get("width", 0.0))
            raw_position = room.get("position") or [0.0, 0.0]
            origin_x, origin_y = float(raw_position[0]), float(raw_position[1])
            bounds = (origin_x, origin_y, origin_x + length, origin_y + width)
            bounds_source = "scene_state.rooms"
        elif isinstance(dimensions, (list, tuple)) and len(dimensions) >= 2:
            length, width = float(dimensions[0]), float(dimensions[1])
            origin_x, origin_y = -length / 2.0, -width / 2.0
            bounds = (origin_x, origin_y, length / 2.0, width / 2.0)
            bounds_source = "declared_dimensions_centered_fallback"
        else:
            # Legacy/fake SceneSmith workers may not expose a room frame.  Preserve
            # their existing contract, but do not claim an indoor-placement audit.
            return
        if length <= 0 or width <= 0:
            raise ValueError(f"invalid SceneSmith room dimensions: {length} x {width}")
        if floor_z is None:
            floor_z = 0.0
        room_height = (
            float(dimensions[2])
            if isinstance(dimensions, (list, tuple)) and len(dimensions) >= 3
            else 3.0
        )

        spawn = declared_spawn
        if spawn is None:
            from packages.usd_composer.composer import _resolve_robot_spawn

            spawn = _resolve_robot_spawn(robot_id, None)
        local = tuple(float(value) for value in spawn.translation_m)
        offset = (origin_x + length / 2.0, origin_y + width / 2.0, 0.0)
        world = (
            tuple(local[index] + offset[index] for index in range(3))
            if frame == "room_center_local"
            else local
        )

        from packages.robots.profiles import get_robot_profile

        radius = float(get_robot_profile(robot_id).footprint_radius_m)
        footprint_inside = (
            bounds[0] + radius <= world[0] <= bounds[2] - radius
            and bounds[1] + radius <= world[1] <= bounds[3] - radius
        )
        wall_clearances = {
            "west": world[0] - bounds[0] - radius,
            "east": bounds[2] - world[0] - radius,
            "south": world[1] - bounds[1] - radius,
            "north": bounds[3] - world[1] - radius,
        }
        required_wall_clearance = float(lock.get("robot_wall_clearance_m", 0.25))
        minimum_wall_clearance = min(wall_clearances.values())
        wall_clearance_passed = bool(
            footprint_inside and minimum_wall_clearance >= required_wall_clearance
        )

        def planar_bounds(record: dict[str, object]) -> tuple[float, float, float, float] | None:
            minimum = record.get("bbox_min")
            maximum = record.get("bbox_max")
            transform = record.get("transform") or {}
            if not (
                isinstance(minimum, (list, tuple))
                and isinstance(maximum, (list, tuple))
                and len(minimum) >= 2
                and len(maximum) >= 2
                and isinstance(transform, dict)
            ):
                return None
            translation = transform.get("translation") or [0.0, 0.0, 0.0]
            rotation = transform.get("rotation_wxyz") or [1.0, 0.0, 0.0, 0.0]
            if not (
                isinstance(translation, (list, tuple))
                and len(translation) >= 2
                and isinstance(rotation, (list, tuple))
                and len(rotation) >= 4
            ):
                return None
            w, x, y, z = (float(value) for value in rotation[:4])
            yaw = math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
            cosine, sine = math.cos(yaw), math.sin(yaw)
            tx, ty = float(translation[0]), float(translation[1])
            corners = []
            for local_x in (float(minimum[0]), float(maximum[0])):
                for local_y in (float(minimum[1]), float(maximum[1])):
                    corners.append(
                        (
                            tx + cosine * local_x - sine * local_y,
                            ty + sine * local_x + cosine * local_y,
                        )
                    )
            return (
                min(point[0] for point in corners),
                min(point[1] for point in corners),
                max(point[0] for point in corners),
                max(point[1] for point in corners),
            )

        obstacle_clearances: list[dict[str, object]] = []
        source_entity_ids = {
            str(predicate.object)
            for predicate in task.initial_predicates
            if predicate.name in {"on", "supported_by"} and predicate.object
        }
        source_center_distances: list[float] = []
        source_centers: list[tuple[float, float]] = []
        for record in scene_objects:
            if str(record.get("object_type") or "").casefold() in {
                "wall",
                "floor",
                "ceiling",
                # Planar robot clearance is only meaningful for obstacles whose
                # vertical extent intersects the robot.  Ceiling-mounted lights
                # were previously projected onto the floor and could reject an
                # otherwise safe spawn directly beneath a 3 m fixture.
                "ceiling_mounted",
            }:
                continue
            record_bounds = planar_bounds(record)
            if record_bounds is None:
                continue
            dx = max(record_bounds[0] - world[0], 0.0, world[0] - record_bounds[2])
            dy = max(record_bounds[1] - world[1], 0.0, world[1] - record_bounds[3])
            clearance = math.hypot(dx, dy) - radius
            record_name = str(record.get("name") or record.get("object_id") or "unknown")
            obstacle_clearances.append(
                {
                    "object": record_name,
                    "clearance_m": round(clearance, 6),
                    "bounds_xy_m": [round(value, 6) for value in record_bounds],
                }
            )
            if record_name in source_entity_ids:
                source_center = (
                    (record_bounds[0] + record_bounds[2]) / 2.0,
                    (record_bounds[1] + record_bounds[3]) / 2.0,
                )
                source_centers.append(source_center)
                source_center_distances.append(
                    math.hypot(world[0] - source_center[0], world[1] - source_center[1])
                )
        obstacle_clearances.sort(key=lambda item: float(item["clearance_m"]))
        nearest_obstacle = obstacle_clearances[0] if obstacle_clearances else None
        required_obstacle_clearance = float(lock.get("robot_obstacle_clearance_m", 0.1))
        obstacle_clearance_passed = bool(
            nearest_obstacle is None
            or float(nearest_obstacle["clearance_m"]) >= required_obstacle_clearance
        )
        source_approach_distance = (
            min(source_center_distances) if source_center_distances else None
        )
        maximum_source_approach = lock.get("robot_max_source_approach_distance_m")
        source_approach_passed = bool(
            maximum_source_approach is None
            or source_approach_distance is None
            or source_approach_distance <= float(maximum_source_approach)
        )
        source_facing_required = bool(lock.get("robot_source_facing_required", False))
        source_facing_tolerance = float(lock.get("robot_source_facing_tolerance_deg", 30.0))
        forward_axis = str(lock.get("robot_forward_axis_local", "+X")).upper()
        local_forward_angles = {"+X": 0.0, "+Y": 90.0, "-X": 180.0, "-Y": -90.0}
        if forward_axis not in local_forward_angles:
            raise ValueError(f"unsupported robot_forward_axis_local: {forward_axis}")
        nearest_source_center = (
            min(
                source_centers,
                key=lambda point: math.hypot(world[0] - point[0], world[1] - point[1]),
            )
            if source_centers
            else None
        )
        source_facing_error: float | None = None
        if nearest_source_center is not None:
            desired_angle = math.degrees(
                math.atan2(nearest_source_center[1] - world[1], nearest_source_center[0] - world[0])
            )
            robot_yaw = float(spawn.rotation_rpy_deg[2])
            actual_angle = robot_yaw + local_forward_angles[forward_axis]
            source_facing_error = abs((actual_angle - desired_angle + 180.0) % 360.0 - 180.0)
        source_facing_passed = bool(
            not source_facing_required
            or (
                source_facing_error is not None
                and source_facing_error <= source_facing_tolerance
            )
        )
        inside = bool(
            footprint_inside
            and wall_clearance_passed
            and obstacle_clearance_passed
            and source_approach_passed
            and source_facing_passed
        )
        audit = {
            "schema_version": "1.1",
            "passed": inside,
            "coordinate_frame": frame,
            "declared_translation_m": list(local),
            "room_to_world_offset_m": list(offset),
            "world_translation_m": list(world),
            "room_bounds_xy_m": list(bounds),
            "room_bounds_source": bounds_source,
            "room_floor_z_m": floor_z,
            "room_ceiling_z_m": floor_z + room_height,
            "robot_footprint_radius_m": radius,
            "footprint_inside_room": footprint_inside,
            "wall_clearance_m": {
                key: round(value, 6) for key, value in wall_clearances.items()
            },
            "minimum_wall_clearance_m": round(minimum_wall_clearance, 6),
            "required_wall_clearance_m": required_wall_clearance,
            "wall_clearance_passed": wall_clearance_passed,
            "nearest_obstacle": nearest_obstacle,
            "required_obstacle_clearance_m": required_obstacle_clearance,
            "obstacle_clearance_passed": obstacle_clearance_passed,
            "source_approach_distance_m": (
                round(source_approach_distance, 6)
                if source_approach_distance is not None
                else None
            ),
            "maximum_source_approach_distance_m": maximum_source_approach,
            "source_approach_passed": source_approach_passed,
            "source_facing_required": source_facing_required,
            "robot_forward_axis_local": forward_axis,
            "nearest_source_center_m": (
                list(nearest_source_center) if nearest_source_center is not None else None
            ),
            "source_facing_error_deg": (
                round(source_facing_error, 6) if source_facing_error is not None else None
            ),
            "source_facing_tolerance_deg": source_facing_tolerance,
            "source_facing_passed": source_facing_passed,
        }
        audit_path = output_dir / "manifests" / "robot_placement_validation.json"
        atomic_write_text(audit_path, json.dumps(audit, indent=2, sort_keys=True) + "\n")
        if not inside:
            raise ValueError(
                f"robot spawn is outside the generated room or unsafe after {frame} "
                f"conversion: world_xy={world[:2]}, bounds={bounds}, radius={radius}, "
                f"wall_clearance={minimum_wall_clearance:.3f}, "
                f"nearest_obstacle={nearest_obstacle}, source_distance={source_approach_distance}, "
                f"source_facing_error={source_facing_error}"
            )

        robot_layer = output_dir / "layers" / "robot.usda"
        layer_text = robot_layer.read_text(encoding="utf-8")
        replacement = "double3 xformOp:translate = (" + ", ".join(str(v) for v in world) + ")"
        layer_text, count = re.subn(
            r"double3 xformOp:translate\s*=\s*\([^)]*\)", replacement, layer_text, count=1
        )
        if count != 1:
            raise RuntimeError("robot layer has no unique xformOp:translate")
        atomic_write_text(robot_layer, layer_text)

        robot_manifest_path = output_dir / "manifests" / "robot.json"
        robot_manifest = json.loads(robot_manifest_path.read_text(encoding="utf-8"))
        robot_manifest["declared_translation_m"] = list(local)
        robot_manifest["translation_m"] = list(world)
        robot_manifest["coordinate_frame"] = "world"
        robot_manifest["declared_coordinate_frame"] = frame
        robot_manifest["room_to_world_offset_m"] = list(offset)
        robot_manifest["placement_validation"] = audit_path.relative_to(output_dir).as_posix()
        atomic_write_text(
            robot_manifest_path, json.dumps(robot_manifest, indent=2, sort_keys=True) + "\n"
        )

    @staticmethod
    def _render_composed_preview(
        output_dir: Path,
        stage_dir: Path,
        stage_manifest_path: Path,
        stage_manifest: dict[str, object],
    ) -> dict[str, object]:
        enabled = os.environ.get("RHG_COMPOSED_PREVIEW", "0").casefold() in {
            "1",
            "true",
            "yes",
        }
        if not enabled:
            return stage_manifest
        started = time.perf_counter()
        preview = stage_dir / "preview.mp4"
        camera_manifest = stage_dir / "preview_camera_manifest.json"
        command = [
            sys.executable,
            str(Path(__file__).resolve().parents[2] / "scripts" / "render_scene_preview.py"),
            str(output_dir / "root.usda"),
            str(preview),
            "--blender",
            _resolve_blender_executable(),
            "--frames",
            os.environ.get("RHG_PREVIEW_FRAMES", "96"),
            "--fps",
            os.environ.get("RHG_PREVIEW_FPS", "24"),
            "--width",
            os.environ.get("RHG_PREVIEW_WIDTH", "960"),
            "--height",
            os.environ.get("RHG_PREVIEW_HEIGHT", "540"),
            "--camera-manifest",
            str(camera_manifest),
        ]
        if hdri := os.environ.get("RHG_PREVIEW_HDRI"):
            command.extend(["--hdri", hdri])
        command.extend(
            [
                "--hdri-strength",
                os.environ.get("RHG_PREVIEW_HDRI_STRENGTH", "0.12"),
            ]
        )
        if material_root := os.environ.get("RHG_PREVIEW_MATERIAL_ROOT"):
            command.extend(["--material-root", material_root])
        run_env = os.environ.copy()
        run_env["RHG_PREVIEW_SPLIT_COMPOSED_IMPORT"] = "1"
        result = subprocess.run(
            command,
            cwd=Path(__file__).resolve().parents[2],
            env=run_env,
            capture_output=True,
            text=True,
            timeout=int(os.environ.get("RHG_COMPOSED_PREVIEW_TIMEOUT_S", "3600")),
            check=False,
        )
        preview_log = stage_dir / "composed_preview.log"
        atomic_write_text(
            preview_log,
            json.dumps(
                {
                    "schema_version": "1.0",
                    "command": command,
                    "returncode": result.returncode,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "output_exists": preview.is_file(),
                    "output_size_bytes": preview.stat().st_size if preview.is_file() else 0,
                    "camera_manifest_exists": camera_manifest.is_file(),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
        if result.returncode or not preview.is_file():
            raise RuntimeError(
                "composed benchmark preview failed "
                f"(returncode={result.returncode}, log={preview_log})"
            )
        if not camera_manifest.is_file():
            raise RuntimeError(
                f"composed benchmark preview has no camera framing audit: {camera_manifest}"
            )
        camera_audit = json.loads(camera_manifest.read_text(encoding="utf-8"))
        if camera_audit.get("passed") is not True:
            raise RuntimeError(f"composed benchmark camera framing failed: {camera_manifest}")
        duration = round(time.perf_counter() - started, 3)
        updated = {
            **stage_manifest,
            "preview_mp4": preview.name,
            "preview_scope": "composed_benchmark_root",
            "preview_source_usd": "../root.usda",
            "composed_preview_duration_s": duration,
            "composed_preview_log": preview_log.name,
            "preview_camera_manifest": camera_manifest.name,
        }
        atomic_write_text(stage_manifest_path, json.dumps(updated, indent=2, sort_keys=True) + "\n")
        timing_path = stage_dir / "timing.json"
        if timing_path.is_file():
            timing = json.loads(timing_path.read_text(encoding="utf-8"))
            timing["composed_preview"] = {
                "duration_s": duration,
                "source_usd": "../root.usda",
                "output": preview.name,
            }
            atomic_write_text(timing_path, json.dumps(timing, indent=2, sort_keys=True) + "\n")
        return updated

    @staticmethod
    def _semantics_layer(task: TaskSpec, bindings: dict[str, str]) -> str:
        entities = []
        for entity in task.entities:
            binding = bindings.get(entity.entity_id, "")
            entities.append(
                f'        def Xform "{entity.entity_id}" {{\n'
                f'            custom string robothousegen_scenesmith_object_id = "{binding}"\n'
                "        }"
            )
        return (
            '#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Z"\n)\n'
            'over Xform "World" {\n    def Xform "Entities" {\n'
            + "\n".join(entities)
            + "\n    }\n}\n"
        )


def render_accepted_final_preview(
    output_dir: Path,
    *,
    accepted: bool,
    hard_gates_passed: bool,
    critic_passed: bool,
) -> Path | None:
    """Render the release video only after the Supervisor's final decision."""

    gate = {
        "schema_version": "1.0",
        "accepted": bool(accepted),
        "hard_gates_passed": bool(hard_gates_passed),
        "critic_passed": bool(critic_passed),
    }
    gate["passed"] = all(gate[key] for key in (
        "accepted",
        "hard_gates_passed",
        "critic_passed",
    ))
    gate_path = output_dir / "manifests" / "final_video_publish_gate.json"
    if not gate["passed"]:
        gate["status"] = "withheld"
        atomic_write_text(gate_path, json.dumps(gate, indent=2, sort_keys=True) + "\n")
        raise RuntimeError("final video withheld because the final quality gate failed")

    stage_dir = output_dir / "scenesmith"
    stage_manifest_path = stage_dir / "stage_manifest.json"
    if not stage_manifest_path.is_file():
        gate["status"] = "withheld"
        gate["failure"] = "stage_manifest_missing"
        atomic_write_text(gate_path, json.dumps(gate, indent=2, sort_keys=True) + "\n")
        raise FileNotFoundError(stage_manifest_path)
    stage_manifest = json.loads(stage_manifest_path.read_text(encoding="utf-8"))
    inner_gate_path = stage_dir / "global_critic_publish_gate.json"
    inner_gate = (
        json.loads(inner_gate_path.read_text(encoding="utf-8"))
        if inner_gate_path.is_file()
        else {}
    )
    if stage_manifest.get("status") != "complete" or inner_gate.get("passed") is not True:
        gate["status"] = "withheld"
        gate["failure"] = "scenesmith_or_inner_global_critic_not_complete"
        atomic_write_text(gate_path, json.dumps(gate, indent=2, sort_keys=True) + "\n")
        raise RuntimeError(str(gate["failure"]))

    updated = SceneGenerationOrchestrator._render_composed_preview(
        output_dir,
        stage_dir,
        stage_manifest_path,
        stage_manifest,
    )
    preview_value = updated.get("preview_mp4")
    preview_candidate = stage_dir / str(preview_value) if preview_value else None
    preview = (
        preview_candidate
        if preview_candidate is not None and preview_candidate.is_file()
        else None
    )
    gate["status"] = "published" if preview is not None else "disabled"
    gate["preview_mp4"] = (
        preview.relative_to(output_dir).as_posix() if preview is not None else None
    )
    atomic_write_text(gate_path, json.dumps(gate, indent=2, sort_keys=True) + "\n")
    return preview
