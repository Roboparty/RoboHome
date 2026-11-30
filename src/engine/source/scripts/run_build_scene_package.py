#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

INTERNAL_PHYSICS_DIR = Path(__file__).resolve().parent / "internal" / "physics_isaac"
if str(INTERNAL_PHYSICS_DIR) not in sys.path:
    sys.path.insert(0, str(INTERNAL_PHYSICS_DIR))

from rhg_visual_scene_package_v16_60 import VISUAL_CONTRACT_NAME, ensure_visual_contract, validate_scene_package


SCENE_FILES = [
    "SceneManifest.v16.json",
    "composition_manifest.runtime.json",
    "task_contract_v16.json",
    "BenchmarkEpisode.v16.json",
    "geometry_audit.json",
    "blender_report.json",
    "structural_material_manifest.json",
    "structural_finish_correction.json",
    "door_design_receipt.json",
    "door_hinge_contract.json",
    "door_physics_verification.json",
    "native_articulation_verification.json",
    "native_articulation_policy.json",
    "shell_geometry_input.json",
    "real_asset_import_audit.json",
    "saved_blend_verification.json",
    "saved_blend_final_geometry.json",
    "semantic_binding_audit.json",
    "functional_dimension_audit.json",
    "functional_layout_requirements.json",
    "functional_layout_readback.json",
    "asset_binding_report.json",
    "annotation_dimension_consumption_report.json",
    "task_binding_sync_report.json",
    "task_entity_contract.json",
    "task_entity_completion.json",
    "task_completion_original_manifest.json",
    "task_completion_original_request.json",
    "task_completed_request.json",
    "original_task_episode.json",
    "task_selection_context.json",
    "task_selection_catalogue.json",
    "original_selection_scope.json",
    "task_candidate_filter_report.json",
    "task_selection_response.json",
    "task_selection_receipt.json",
    "compiled_scene_request.json",
    "asset_catalog_coverage.json",
    "generated_annotation_retrieval_report.json",
    "metric_layout_spec.json",
    "metric_freeze_receipt.json",
    "metric_layout_verification.json",
    "assembly_numeric_source.json",
    "independent_saved_geometry.json",
    "blueprint.svg",
    "blueprint_support_heights.svg",
    "blueprint_support_table.json",
    "blueprint_operating_spaces.svg",
    "original_scene_request.json",
    "joint_search_report.json",
    "request_projection.json",
    "consumed_attribute_records.jsonl",
    "attribute_consumption_receipt.json",
    "original_template/task_contract_v16.json",
    "original_template/BenchmarkEpisode.v16.json",
    "original_template/SceneManifest.v16.json",
    "original_template/composition_manifest.runtime.json",
]

ROOT_REPORTS = [
    "asset_library_contract.json",
    "manual_acceptance_preview_report_v16_21p.json",
    "scene_generation_quality_summary_v16_5.json",
    "geometry_audit_summary.json",
    "semantic_audit_summary_v14.json",
    "visual_review_score_v16_13_generation_only.json",
    "blender_batch_report.json",
]


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def find_scenes(source_root: Path) -> list[Path]:
    if source_root.name.startswith("fullhome_asset_v16_") and source_root.is_dir():
        return [source_root]
    return sorted(path for path in source_root.glob("fullhome_asset_v16_*") if path.is_dir())


def copy_if_exists(src: Path, dst: Path) -> bool:
    if not src.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a lightweight canonical Scene Package folder from a RoboHavenGen generation output."
    )
    parser.add_argument("--source-root", required=True, type=Path, help="Generation output root or one fullhome_asset_v16_* scene directory.")
    parser.add_argument("--out", required=True, type=Path, help="Output Scene Package directory.")
    parser.add_argument("--copy-blend", action="store_true", help="Also copy .blend files. Off by default to keep packages lightweight.")
    parser.add_argument(
        "--visual-asset-root",
        type=Path,
        default=None,
        help="Root containing HDRI/PBR resources. Defaults to RHG_VISUAL_ASSET_ROOT or RHG_LIBRARY_ROOT (the unified asset library).",
    )
    parser.add_argument(
        "--visual-config",
        type=Path,
        default=None,
        help="Input-driven visual pipeline config. Defaults to configs/visual_pipeline_v17.json.",
    )
    parser.add_argument("--skip-visual-contract", action="store_true", help="Only copy legacy package files; do not author v16.60 visual contract.")
    args = parser.parse_args()

    source_root = args.source_root.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    scenes = find_scenes(source_root)
    report: dict[str, Any] = {
        "schema": "robohavengen.scene_package.lightweight.v0_1",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "source_root": str(source_root),
        "output_root": str(out),
        "copy_blend": bool(args.copy_blend),
        "scene_count": len(scenes),
        "scenes": [],
        "root_reports": [],
    }

    root_for_reports = source_root if not source_root.name.startswith("fullhome_asset_v16_") else source_root.parent
    for name in ROOT_REPORTS:
        src = root_for_reports / name
        copied = copy_if_exists(src, out / "reports" / name)
        report["root_reports"].append({"name": name, "source": str(src), "copied": copied})

    for scene_dir in scenes:
        scene_out = out / "scenes" / scene_dir.name
        row: dict[str, Any] = {
            "scene_id": scene_dir.name,
            "source": str(scene_dir),
            "files": [],
            "blend": None,
        }
        for name in SCENE_FILES:
            src = scene_dir / name
            copied = copy_if_exists(src, scene_out / name)
            row["files"].append({"name": name, "source": str(src), "copied": copied})
        if (scene_dir/'metric_layout_spec.json').is_file():
            camera_file=scene_dir/'camera_manifest.json'
            if camera_file.is_file():
                camera=load_json(camera_file)
                if camera.get('profile')=='overview':
                    sys.path.insert(0,str(Path(__file__).parent/'internal/scene_generation/real_assets'))
                    from presentation_windows import overview_views_valid
                    if not overview_views_valid(camera.get('views',[])):
                        raise ValueError('Packaged overview requires the fixed top and oblique camera contract')
                for view in camera.get('views',[]):
                    image=Path(view['path'])
                    if not image.resolve().is_relative_to(scene_dir.resolve()):
                        raise ValueError('Rendered view is outside its scene directory')
                    expected=view['sha256']
                    if hashlib.sha256(image.read_bytes()).hexdigest()!=expected:
                        raise ValueError('Rendered view changed before packaging')
                    relative=Path('previews')/image.name
                    copy_if_exists(image,scene_out/relative)
                    view['source_path']=view['path'];view['path']=relative.as_posix()
                    row['files'].append({'name':relative.as_posix(),'source':str(image),'copied':True,'sha256':expected})
                camera['cameras']=camera['views']
                camera['diagnostic_paths']={v['name']:v['path'] for v in camera['views']}
                (scene_out/'camera_manifest.json').write_text(json.dumps(camera,indent=2)+'\n')
            copy_if_exists(scene_dir/'render_audit.json',scene_out/'render_audit.json')
        blend = scene_dir / f"{scene_dir.name}.blend"
        if (scene_dir/'native_articulation_policy.json').is_file():
            sys.path.insert(0,str(Path(__file__).parent/'internal/scene_generation/real_assets'))
            from native_scene_contract import validate as validate_native
            if not validate_native(scene_dir)['passed']:raise ValueError('Native scene evidence missing or changed')
            native=load_json(scene_dir/'native_articulation_verification.json')
            for name,digest in native['evidence_sha256'].items():
                copy_if_exists(scene_dir/name,scene_out/name)
                row['files'].append({'name':name,'copied':True,'sha256':digest})
            row['active_physics_runtime']=native['active_runtime']
        if (scene_dir/'door_physics_verification.json').is_file():
            verification=load_json(scene_dir/'door_physics_verification.json')
            for name,digest in verification['evidence_sha256'].items():
                evidence=(scene_dir/name).resolve()
                if not evidence.is_relative_to(scene_dir.resolve()) or hashlib.sha256(evidence.read_bytes()).hexdigest()!=digest:
                    raise ValueError('Door physics package evidence changed: '+name)
                copy_if_exists(evidence,scene_out/name)
                row['files'].append({'name':name,'copied':True,'sha256':digest})
        if args.copy_blend and blend.exists():
            copy_if_exists(blend, scene_out / blend.name)
            row["blend"] = {"source": str(blend), "copied": True, "mode": "copy"}
        else:
            row["blend"] = {"source": str(blend), "copied": False, "mode": "reference",
                            "exists": blend.is_file(), "reason": "reference_only" if blend.is_file() else "missing"}
        if not args.skip_visual_contract and (scene_out / "SceneManifest.v16.json").exists():
            contract = ensure_visual_contract(
                scene_out, args.visual_asset_root, args.visual_config,
                use_packaged_config=False, allow_blend_export=bool(row["blend"]["copied"]),
            )
            row["visual_contract"] = {
                "name": VISUAL_CONTRACT_NAME,
                "path": str(scene_out / VISUAL_CONTRACT_NAME),
                "passed": contract.get("passed"),
                "issues": contract.get("issues", []),
                "default_camera": (contract.get("cameras") or {}).get("default_camera"),
                "material_roles": sorted((contract.get("materials") or {}).keys()),
            }
        else:
            row["visual_contract"] = {"name": VISUAL_CONTRACT_NAME, "copied": False, "reason": "disabled_or_missing_manifest"}
        sync_path = scene_out / 'task_binding_sync_report.json'
        if sync_path.is_file():
            source_manifest = load_json(scene_dir / 'SceneManifest.v16.json')
            packaged_manifest = load_json(scene_out / 'SceneManifest.v16.json')
            runtime_manifest = load_json(scene_dir / 'composition_manifest.runtime.json')
            for key in ('entities', 'interaction_anchors'):
                if source_manifest.get(key) != packaged_manifest.get(key):
                    raise ValueError('Packaging changed bound geometry: ' + key)
            if ('floor_plan' in packaged_manifest
                    and packaged_manifest['floor_plan'] != runtime_manifest.get('floor_plan')):
                raise ValueError('Packaged floor plan differs from the measured runtime scene')
            sync = load_json(sync_path)
            source_hash = hashlib.sha256((scene_dir / 'SceneManifest.v16.json').read_bytes()).hexdigest()
            if source_hash != sync['scene_manifest_sha256']:
                raise ValueError('Task coordinate receipt belongs to another source scene')
            package_hash = hashlib.sha256((scene_out / 'SceneManifest.v16.json').read_bytes()).hexdigest()
            # Visual packaging adds floor-plan/visual-contract fields. Preserve
            # the source checksum and identify the resulting package separately.
            provenance = {'source_scene_manifest_sha256': source_hash,
                          'packaged_scene_manifest_sha256': package_hash,
                          'packaging_entities_and_anchors_unchanged': True}
            sync.update(provenance)
            sync_path.write_text(json.dumps(sync, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            episode_path = scene_out / 'BenchmarkEpisode.v16.json'
            episode = load_json(episode_path)
            episode['geometry_binding_sync'].update(provenance)
            episode_path.write_text(json.dumps(episode, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            row['task_binding_package_provenance'] = provenance
        validation = validate_scene_package(scene_out, require_visual_contract=not args.skip_visual_contract)
        row["visual_contract"].update(validation.pop("visual_contract"))
        row.update(validation)
        report["scenes"].append(row)

    report["capabilities"] = {
        name: bool(scenes) and all(scene["capabilities"][name] for scene in report["scenes"])
        for name in ("metadata_ready", "usd_export_ready", "sim_ready")
    }
    passed = report["capabilities"]["metadata_ready"]
    report["passed"] = passed
    (out / "scene_package_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
