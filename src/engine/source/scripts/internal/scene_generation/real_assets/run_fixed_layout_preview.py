"""Run fixed-layout real asset binding and Blender with explicit acceptance gates."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

from source_probe_contract import dependency_hashes_match, DependencyHashMemo, implementation_signature, record_implementation_matches, configure_preparation_context, parse_blender_version

ROOM_IDS = {"living", "dining", "master", "guest", "kitchen", "bath", "balcony"}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def file_signature(paths):
    records = {}
    for path in sorted(set(map(Path, paths)), key=str):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        records[str(path)] = digest.hexdigest()
    return records


def run_stage(name, command, log_dir, extra_env):
    log_dir.mkdir(parents=True, exist_ok=True)
    log = log_dir / (name + ".log")
    started = time.time()
    print(json.dumps({"event": "stage_start", "stage": name, "log": str(log)}), flush=True)
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT,
                                env={**os.environ, **extra_env}, check=False)
    record = {"name": name, "command": command, "exit_code": result.returncode,
              "passed": result.returncode == 0, "elapsed_s": round(time.time() - started, 3),
              "log": str(log)}
    print(json.dumps({"event": "stage_done", **record}), flush=True)
    return record


def source_measurement_decision(entity, probe, current_implementation, *, dependency_memo=None, blender_version=None):
    record = probe.get('lookup',{}).get(entity.get('source_geometry_probe_key'),{})
    def reject(reason):
        return {'passed':False,'reason':reason}
    if not record:
        return reject('geometry_record_missing')
    if record.get('passed') is not True:
        return reject('source_preparation_rejected' if record.get('rejection_schema') else 'source_preparation_failed')
    if blender_version and record.get('blender_version') != blender_version:
        return reject('blender_version_changed')
    for field in ('canonical_path','runtime_path','asset_sha256','runtime_sha256'):
        if record.get(field) != entity.get(field):
            return reject('source_content_identity_changed')
    if record.get('source_frame_contract') or record.get('probe_implementation_scope'):
        if record.get('source_frame_contract') != {name:entity.get(name) for name in ('canonical_front_axis','units','up_axis')}:
            return reject('source_coordinate_frame_changed')
    if not record_implementation_matches(record,current_implementation):
        return reject('import_or_material_rules_changed')
    dependencies = record.get('source_dependency_sha256',{})
    if not dependencies:
        return reject('dependency_evidence_missing')
    memo = dependency_memo or DependencyHashMemo()
    try:
        for path,expected in dependencies.items():
            if memo.digest(path) != expected:
                return reject('source_content_changed' if path in (entity.get('canonical_path'),entity.get('runtime_path')) else 'texture_or_dependency_changed')
    except OSError:
        return reject('source_or_dependency_unavailable')
    try:
        expected,actual = entity.get('source_dimensions_m',[]),record.get('dimensions_m',[])
        if len(expected) != 3 or len(actual) != 3 or any(not math.isfinite(float(a)) or abs(float(a)-float(b)) > 1e-6 for a,b in zip(expected,actual)):
            return reject('source_dimension_evidence_changed')
    except (TypeError,ValueError):
        return reject('source_dimension_evidence_invalid')
    return {'passed':True,'reason':'qualified_source_cache_hit'}


def selected_sources_measured(entities, probe, current_implementation, *, dependency_memo=None, blender_version=None):
    memo = dependency_memo or DependencyHashMemo()
    return bool(entities) and all(source_measurement_decision(entity,probe,current_implementation,
        dependency_memo=memo,blender_version=blender_version)['passed'] for entity in entities)


def verify_render_image(path, expected_size=None):
    from PIL import Image, ImageStat
    try:
        with Image.open(path) as image:
            image.load()
            if expected_size and image.size != tuple(expected_size):
                return {"passed": False, "reason": "wrong_render_dimensions", "size": list(image.size)}
            thumbnail = image.convert("RGB")
            thumbnail.thumbnail((256, 256))
            deviation = max(ImageStat.Stat(thumbnail).stddev)
            return {"passed": deviation > 5, "size": list(image.size),
                    "pixel_stddev": round(deviation, 3), "reason": "decoded" if deviation > 5 else "blank_render"}
    except (OSError, ValueError) as error:
        return {"passed": False, "reason": f"invalid_image: {error}"}


def check_saved_blend_evidence(scene):
    try:
        evidence = read_json(scene / "saved_blend_verification.json")
        files = [scene / (scene.name + ".blend"), scene / "real_asset_import_audit.json"]
        hashes = file_signature(files)
        passed = (evidence.get("passed") is True and evidence.get("blend_sha256") == hashes[str(files[0])]
                  and evidence.get("import_audit_sha256") == hashes[str(files[1])])
        return {"passed": passed, "reason": "verified" if passed else "stale_or_failed_reopen_evidence"}
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {"passed": False, "reason": str(error)}


def check_delivery(scene, expected_size=None):
    failures = []
    try:
        audit = read_json(scene / "real_asset_import_audit.json")
        if audit.get("passed") is not True:
            failures.append("import_geometry_material_audit_failed")
        if audit.get("input_entity_count", 0) <= 0 or audit.get("imported_count") != audit.get("input_entity_count"):
            failures.append("real_asset_coverage_incomplete")
        if audit.get("failed_count", 1) != 0 or audit.get("import_fallback_count", 1) != 0:
            failures.append("import_failure_or_fallback")
        if audit.get("materials_preserved") is not True or audit.get("render_skipped"):
            failures.append("material_or_render_acceptance_incomplete")
        cameras = read_json(scene / "camera_manifest.json")
        views = cameras.get("views", [])
        rooms = {view.get("room_id") for view in views}
        if not ROOM_IDS.issubset(rooms):
            failures.append("missing_room_views:" + ",".join(sorted(ROOM_IDS - rooms)))
        names = {view.get("name") for view in views}
        if not {"diagnostic_top", "diagnostic_oblique"}.issubset(names):
            failures.append("missing_whole_home_views")
        image_checks = {}
        for view in views:
            path = Path(view.get("path", ""))
            if not path.is_file() or path.stat().st_size == 0:
                failures.append("missing_image:" + str(path))
                continue
            image_checks[str(path)] = verify_render_image(path, expected_size)
            if not image_checks[str(path)]["passed"]:
                failures.append("invalid_render:" + str(path))
        blend = scene / (scene.name + ".blend")
        if not blend.is_file() or blend.stat().st_size == 0:
            failures.append("missing_blend")
        if not check_saved_blend_evidence(scene)["passed"]:
            failures.append("saved_blend_reopen_or_packed_content_unverified")
        manifest = read_json(scene / "composition_manifest.runtime.json")
        if any(entity.get("procedural_kind") or not entity.get("canonical_path")
               for entity in manifest["entities"]):
            failures.append("unbound_procedural_entity")
        return {"passed": not failures, "failures": failures, "view_count": len(views),
                "room_count": len(rooms & ROOM_IDS), "entity_count": len(manifest["entities"]),
                "image_checks": image_checks}
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {"passed": False, "failures": failures + [f"{type(error).__name__}: {error}"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline-root", "out-root", "library-root", "helpers-dir", "blender", "render-module"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--scene-ids", nargs="+", default=["fullhome_asset_v16_000"])
    parser.add_argument("--samples", type=int, default=64)
    parser.add_argument("--width", type=int, default=1600)
    parser.add_argument("--height", type=int, default=1100)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--geometry-probe", type=Path)
    parser.add_argument("--orientation-overrides", type=Path)
    parser.add_argument("--source-candidates", type=Path)
    args = parser.parse_args()
    version_output=subprocess.run([str(args.blender),'--version'],capture_output=True,text=True,check=True,timeout=30).stdout
    blender_version=parse_blender_version(version_output)
    mdl_paths=[path for path in os.environ.get('RHG_MDL_SEARCH_PATH','').split(os.pathsep) if path]
    configure_preparation_context(mdl_paths,blender_version=blender_version)
    code = Path(__file__).resolve().parent
    report = {"schema": "rhg.fixed_layout.real_assets.run.v1", "scenes": [], "passed": False}
    args.out_root.mkdir(parents=True, exist_ok=True)
    report_path = args.out_root / "run_report.json"
    probe_path = args.geometry_probe or args.out_root / "source_geometry_probe.json"
    orientation_path = args.orientation_overrides or os.environ.get(
        "RHG_FIXED_ORIENTATION_OVERRIDES", code / "source_orientation_overrides.json")
    orientation_path = Path(orientation_path)
    probe_implementation = implementation_signature(code, args.helpers_dir)
    previous = read_json(report_path) if args.resume and report_path.exists() else {}
    previous_scenes = {row["scene_id"]: row for row in previous.get("scenes", [])}
    for scene_id in args.scene_ids:
        baseline, scene = args.baseline_root / scene_id, args.out_root / scene_id
        scene.mkdir(parents=True, exist_ok=True)
        inputs = [baseline / "composition_manifest.runtime.json", baseline / "SceneManifest.v16.json",
                  baseline / "blender_report.json", baseline / (scene_id + ".blend"),
                  args.library_root / "registry/asset_index.sqlite3", args.library_root / "registry/manifest.json",
                  args.render_module, *code.glob("*.py"), *args.helpers_dir.rglob("*.py")]
        if orientation_path.is_file():
            inputs.append(orientation_path)
        if args.source_candidates:
            inputs.append(args.source_candidates)
        signature = file_signature(inputs)
        settings = {"samples": args.samples, "width": args.width, "height": args.height,
                    "blender": str(args.blender), "blender_version":blender_version,"library_root": str(args.library_root)}
        row = {"scene_id": scene_id, "input_sha256": signature, "settings": settings, "stages": []}
        previous_row = previous_scenes.get(scene_id, {})
        if args.resume and previous_row.get("input_sha256") == signature and previous_row.get("settings") == settings:
            cached_paths = previous_row.get("delivery_sha256", {})
            try:
                cache_matches = bool(cached_paths) and file_signature(cached_paths) == cached_paths
            except OSError:
                cache_matches = False
            if cache_matches and check_delivery(scene, (args.width, args.height))["passed"]:
                row = {**previous_row, "resumed_verified": True}
                report["scenes"].append(row)
                continue
        extra_env = {"OMP_NUM_THREADS": "16", "OPENBLAS_NUM_THREADS": "16",
                     "RHG_PREPARATION_BLENDER_VERSION":blender_version,
                     "CUDA_VISIBLE_DEVICES": os.environ.get("CUDA_VISIBLE_DEVICES", "0"),
                     "RHG_RENDER_IMPORT_FAILURE_FALLBACK": "0", "RHG_PRESERVE_ASSET_MATERIALS": "1",
                     "RHG_REAL_ASSET_CERTIFICATE_SCALE": "0", "RHG_PROCEDURAL_ALGORITHM_ONLY": "0"}
        bind = [sys.executable, str(code / "bind_fixed_layout.py"), "--source-scene", str(baseline),
                "--output-scene", str(scene), "--library-root", str(args.library_root),
                "--helpers-dir", str(args.helpers_dir), "--geometry-probe", str(probe_path)]
        if orientation_path.is_file():
            bind.extend(["--orientation-overrides", str(orientation_path)])
        if args.source_candidates:
            bind.extend(["--source-candidates", str(args.source_candidates)])
        measured = False
        for attempt in range(8):
            stage = run_stage(f"binding_{attempt}", bind, scene / "logs", extra_env)
            row["stages"].append(stage)
            if not stage["passed"]:
                break
            manifest = read_json(scene / "composition_manifest.runtime.json")
            probe = read_json(probe_path) if probe_path.exists() else {}
            if selected_sources_measured(manifest["entities"], probe, probe_implementation):
                measured = True
                break
            command = [str(args.blender), "--background", "--python-exit-code", "1", "--python",
                       str(code / "probe_selected_assets.py"), "--", "--manifest",
                       str(scene / "composition_manifest.runtime.json"), "--out", str(probe_path),
                       "--helpers-dir", str(args.helpers_dir), "--render-new-source-previews"]
            stage = run_stage(f"source_probe_{attempt}", command, scene / "logs", extra_env)
            row["stages"].append(stage)
            if stage["exit_code"] not in (0, 1) or not probe_path.exists():
                break
            probe = read_json(probe_path)
            if probe.get("manifest_sha256") != file_signature([scene / "composition_manifest.runtime.json"])[str(scene / "composition_manifest.runtime.json")]:
                break
            stage["candidate_rejections_available"] = not stage["passed"]
        if measured:
            render = [str(args.blender), "--background", "--python-exit-code", "1", "--python",
                      str(code / "blender_replace_render.py"), "--", "--baseline-scene", str(baseline),
                      "--scene", str(scene), "--helpers-dir", str(args.helpers_dir),
                      "--render-module", str(args.render_module), "--samples", str(args.samples),
                      "--width", str(args.width), "--height", str(args.height)]
            row["stages"].append(run_stage("blender", render, scene / "logs", extra_env))
            if row["stages"][-1]["passed"]:
                reopen = [str(args.blender), "--background", "--python-exit-code", "1", "--python",
                          str(code / "verify_saved_blend.py"), "--", "--scene", str(scene)]
                row["stages"].append(run_stage("saved_blend_verification", reopen, scene / "logs", extra_env))
        row["delivery"] = check_delivery(scene, (args.width, args.height)) if measured and row["stages"][-1]["passed"] else {
            "passed": False, "failures": ["binding_or_source_measurement_or_blender_stage_failed"]}
        row["passed"] = row["delivery"]["passed"]
        if row["passed"]:
            manifest = read_json(scene / "composition_manifest.runtime.json")
            camera = read_json(scene / "camera_manifest.json")
            artifacts = [scene / (scene_id + ".blend"), scene / "composition_manifest.runtime.json",
                         scene / "SceneManifest.v16.json", scene / "asset_binding_report.json",
                         scene / "real_asset_import_audit.json", scene / "camera_manifest.json",
                         scene / "saved_blend_verification.json",
                         *[Path(view["path"]) for view in camera["views"]]]
            for entity in manifest["entities"]:
                artifacts.extend([Path(entity["canonical_path"]), Path(entity.get("runtime_path") or entity["canonical_path"])])
            audit = read_json(scene / "real_asset_import_audit.json")
            artifacts.extend(Path(path) for path in audit.get("external_resource_sha256", {}))
            for entity in manifest["entities"]:
                artifacts.extend(Path(path) for path in entity.get("source_dependency_sha256", {}))
            row["delivery_sha256"] = file_signature(artifacts)
        report["scenes"].append(row)
        report["passed"] = len(report["scenes"]) == len(args.scene_ids) and all(r.get("passed") for r in report["scenes"])
        write_json(report_path, report)
        if not row["passed"]:
            return 1
    report["passed"] = all(row.get("passed") for row in report["scenes"])
    write_json(report_path, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
