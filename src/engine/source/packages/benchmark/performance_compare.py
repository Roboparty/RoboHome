from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from packages.core.files import atomic_write_text

CertificationKey = tuple[str, str]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _summary(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    ordered = sorted(values)
    p95_index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return {
        "count": float(len(ordered)),
        "median_s": round(statistics.median(ordered), 6),
        "p95_s": round(ordered[p95_index], 6),
        "max_s": round(ordered[-1], 6),
    }


def _load_batch(root: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    manifest_path = root / "batch_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    trials: dict[str, dict[str, Any]] = {}
    for result in manifest.get("results") or []:
        scene_id = str(result["scene_id"])
        trial_path = Path(result["output"]) / "trial_run_report.json"
        if not trial_path.is_file():
            trial_path = root / Path(result["output"]).name / "trial_run_report.json"
        if not trial_path.is_file():
            raise FileNotFoundError(f"trial report missing for {scene_id}: {trial_path}")
        trials[scene_id] = json.loads(trial_path.read_text(encoding="utf-8"))
    return manifest, trials


def _load_certifications(
    path: Path | None,
) -> tuple[dict[CertificationKey, dict[str, Any]], dict[str, Any] | None]:
    if path is None:
        return {}, None
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(resolved)
    records: dict[CertificationKey, dict[str, Any]] = {}
    with resolved.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            record = json.loads(line)
            asset_id = str(record.get("asset_id", ""))
            asset_sha256 = str(record.get("asset_sha256", ""))
            if not asset_id or len(asset_sha256) != 64:
                raise ValueError(
                    f"invalid certification identity at {resolved}:{line_number}"
                )
            key = (asset_id, asset_sha256)
            if key in records and records[key] != record:
                raise ValueError(f"conflicting duplicate certification: {key}")
            records[key] = record
    return records, {
        "path": str(resolved),
        "sha256": _sha256(resolved),
        "record_count": len(records),
    }


def _scenario_bundle_identity(
    manifest: dict[str, Any], batch_root: Path
) -> dict[str, str | None]:
    declared = Path(str(manifest["scenario_bundle"]))
    repository_copy = Path(__file__).resolve().parents[2] / "examples" / declared.name
    candidates = (declared, batch_root / declared.name, repository_copy)
    path = next((item for item in candidates if item.is_file()), None)
    recorded_hash = manifest.get("scenario_bundle_sha256")
    digest = _sha256(path) if path is not None else recorded_hash
    return {
        "declared_path": str(declared),
        "resolved_path": str(path.resolve()) if path is not None else None,
        "sha256": str(digest) if digest else None,
    }


def _aggregate(
    manifest: dict[str, Any],
    trials: dict[str, dict[str, Any]],
    root: Path,
    certifications: dict[CertificationKey, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    results = list(manifest.get("results") or [])
    wall = [float(item["duration_s"]) for item in results]
    total = [float(item["stage_timings_s"]["total"]) for item in trials.values()]
    stages: dict[str, list[float]] = defaultdict(list)
    retry_counts: list[int] = []
    hash_hits = 0
    hash_misses = 0
    cache_reports = 0
    hard_passed = 0
    task_passed = 0
    certified = 0
    external_certifications_matched = 0
    hq_a = 0
    production_eligible = 0
    quality_tiers: dict[str, int] = defaultdict(int)
    fidelity_values: dict[str, list[float]] = defaultdict(list)
    selected = 0
    for scene_id, trial in trials.items():
        for stage, duration in (trial.get("stage_timings_s") or {}).items():
            stages[str(stage)].append(float(duration))
        retry_counts.append(
            int(trial.get("asset_reselection_count", 0))
            + int(trial.get("automatic_render_retry_count", 0))
        )
        sha_stats = ((trial.get("cache_stats") or {}).get("file_sha256") or {})
        if "hits" in sha_stats and "misses" in sha_stats:
            hash_hits += int(sha_stats["hits"])
            hash_misses += int(sha_stats["misses"])
            cache_reports += 1
        result = next(item for item in results if str(item["scene_id"]) == scene_id)
        scene_root = Path(result["output"])
        if not scene_root.is_dir():
            scene_root = root / Path(result["output"]).name
        hard_path = scene_root / "all_hard_checks.json"
        task_path = scene_root / "pick_move_place_task.json"
        if hard_path.is_file():
            hard_passed += int(
                json.loads(hard_path.read_text(encoding="utf-8")).get("passed") is True
            )
        if task_path.is_file():
            task_passed += int(
                json.loads(task_path.read_text(encoding="utf-8")).get("passed") is True
            )
        for descriptor_path in scene_root.glob("asset_descriptors/*/asset_descriptor.json"):
            selected += 1
            descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
            certification = descriptor.get("certification")
            if not isinstance(certification, dict) and certifications:
                certification = certifications.get(
                    (str(descriptor.get("asset_id", "")), str(descriptor.get("sha256", "")))
                )
                external_certifications_matched += int(isinstance(certification, dict))
            if isinstance(certification, dict):
                certified += 1
                tier = str(certification.get("quality_tier", "UNKNOWN"))
                quality_tiers[tier] += 1
                hq_a += int(tier == "HQ-A")
                production_eligible += int(certification.get("production_eligible") is True)
                fidelity = certification.get("fidelity")
                if isinstance(fidelity, dict):
                    for dimension, score in fidelity.items():
                        if isinstance(score, int | float):
                            fidelity_values[str(dimension)].append(float(score))
    if selected == 0:
        selected = sum(int(item.get("selected_asset_count", 0)) for item in results)
    return {
        "scene_count": len(results),
        "driver_wall_time": _summary(wall),
        "pipeline_total": _summary(total),
        "stages": {key: _summary(value) for key, value in sorted(stages.items())},
        "retries": {
            "total": sum(retry_counts),
            "per_scene": retry_counts,
        },
        "cache": {
            "file_sha256_reports": cache_reports,
            "file_sha256_hits": hash_hits if cache_reports else None,
            "file_sha256_misses": hash_misses if cache_reports else None,
            "file_sha256_hit_rate": (
                round(hash_hits / (hash_hits + hash_misses), 6)
                if hash_hits + hash_misses
                else None
            ),
        },
        "quality": {
            "selected_asset_count": selected,
            "certified_asset_count": certified,
            "certification_coverage_ratio": (
                round(certified / selected, 6) if selected else None
            ),
            "external_certifications_matched": external_certifications_matched,
            "quality_tier_counts": dict(sorted(quality_tiers.items())),
            "hq_a_asset_count": hq_a if certified else None,
            "hq_a_ratio": round(hq_a / certified, 6) if certified else None,
            "hq_a_ratio_selected": round(hq_a / selected, 6) if selected and certified else None,
            "production_eligible_asset_count": production_eligible if certified else None,
            "production_eligible_ratio_selected": (
                round(production_eligible / selected, 6) if selected and certified else None
            ),
            "fidelity_median_by_dimension": {
                dimension: round(statistics.median(values), 6)
                for dimension, values in sorted(fidelity_values.items())
            },
            "not_measured_reason": (
                None
                if certified
                else "selected descriptors were not joined to AssetCertification/1.0 evidence"
            ),
        },
        "hard_checks": {
            "layout_scene_pass_count": hard_passed,
            "layout_scene_pass_rate": round(hard_passed / len(results), 6) if results else None,
            "task_pass_count": task_passed,
            "task_pass_rate": round(task_passed / len(results), 6) if results else None,
        },
    }


def _delta(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for metric in ("median_s", "p95_s", "max_s"):
        before = baseline["pipeline_total"][metric]
        after = candidate["pipeline_total"][metric]
        output[metric] = {
            "baseline": before,
            "candidate": after,
            "delta_s": round(after - before, 6),
            "speedup_fraction": round((before - after) / before, 6) if before else None,
        }
    return output


def compare_batches(
    baseline_root: Path,
    candidate_root: Path,
    *,
    baseline_certifications: Path | None = None,
    candidate_certifications: Path | None = None,
) -> dict[str, Any]:
    baseline_manifest, baseline_trials = _load_batch(baseline_root)
    candidate_manifest, candidate_trials = _load_batch(candidate_root)
    baseline_ids = [str(item["scene_id"]) for item in baseline_manifest["results"]]
    candidate_ids = [str(item["scene_id"]) for item in candidate_manifest["results"]]
    if baseline_ids != candidate_ids:
        raise ValueError("benchmark scene IDs or ordering differ")
    baseline_bundle = _scenario_bundle_identity(baseline_manifest, baseline_root)
    candidate_bundle = _scenario_bundle_identity(candidate_manifest, candidate_root)
    if baseline_bundle["sha256"] and candidate_bundle["sha256"]:
        if baseline_bundle["sha256"] != candidate_bundle["sha256"]:
            raise ValueError("benchmark scenario bundles differ; comparison is invalid")
        bundle_evidence = "sha256"
    elif baseline_bundle["declared_path"] == candidate_bundle["declared_path"]:
        bundle_evidence = "identical_declared_path_only"
    else:
        raise ValueError("scenario bundle identity cannot be proven")
    baseline_records, baseline_certification_evidence = _load_certifications(
        baseline_certifications
    )
    candidate_records, candidate_certification_evidence = _load_certifications(
        candidate_certifications
    )
    baseline = _aggregate(
        baseline_manifest,
        baseline_trials,
        baseline_root,
        baseline_records,
    )
    candidate = _aggregate(
        candidate_manifest,
        candidate_trials,
        candidate_root,
        candidate_records,
    )
    return {
        "schema_version": "1.0",
        "comparison_valid": True,
        "same_scene_ids_and_order": True,
        "scenario_bundle_identity": {
            "evidence": bundle_evidence,
            "sha256": baseline_bundle["sha256"],
            "baseline": baseline_bundle,
            "candidate": candidate_bundle,
        },
        "baseline_root": str(baseline_root.resolve()),
        "candidate_root": str(candidate_root.resolve()),
        "certification_evidence": {
            "baseline": baseline_certification_evidence,
            "candidate": candidate_certification_evidence,
        },
        "baseline": baseline,
        "candidate": candidate,
        "pipeline_total_delta": _delta(baseline, candidate),
        "claim_policy": (
            "Only measured fields are compared. Missing cache or HQ-A evidence remains null; "
            "no acceleration or quality claim is inferred from missing data."
        ),
    }


def summarize_batch(root: Path) -> dict[str, Any]:
    manifest, trials = _load_batch(root)
    return {
        "schema_version": "1.0",
        "root": str(root.resolve()),
        "scenario_bundle_identity": _scenario_bundle_identity(manifest, root),
        "metrics": _aggregate(manifest, trials, root),
        "claim_policy": (
            "Missing cache or AssetCertification evidence is null and is not inferred."
        ),
    }


def write_batch_summary(root: Path, output_dir: Path) -> dict[str, Any]:
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite benchmark summary: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    report = summarize_batch(root)
    atomic_write_text(
        output_dir / "benchmark_summary.json",
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return report


def build_quality_contact_sheet(
    baseline_root: Path,
    candidate_root: Path,
    output: Path,
    *,
    maximum_scenes: int = 10,
) -> int:
    baseline_manifest, _ = _load_batch(baseline_root)
    candidate_manifest, _ = _load_batch(candidate_root)
    baseline_results = {str(item["scene_id"]): item for item in baseline_manifest["results"]}
    candidate_results = {str(item["scene_id"]): item for item in candidate_manifest["results"]}
    scene_ids = [
        scene_id for scene_id in baseline_results if scene_id in candidate_results
    ][:maximum_scenes]
    rows: list[tuple[str, Path, Path]] = []
    for scene_id in scene_ids:
        left_declared = Path(str(baseline_results[scene_id].get("final_image", "")))
        right_declared = Path(str(candidate_results[scene_id].get("final_image", "")))
        left = (
            left_declared
            if left_declared.is_file()
            else baseline_root
            / Path(baseline_results[scene_id]["output"]).name
            / left_declared.name
        )
        right = (
            right_declared
            if right_declared.is_file()
            else candidate_root
            / Path(candidate_results[scene_id]["output"]).name
            / right_declared.name
        )
        if left.is_file() and right.is_file():
            rows.append((scene_id, left, right))
    if not rows:
        return 0
    cell_w, cell_h, label_h = 480, 320, 34
    sheet = Image.new("RGB", (cell_w * 2, (cell_h + label_h) * len(rows)), "white")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()
    for row, (scene_id, left, right) in enumerate(rows):
        y = row * (cell_h + label_h)
        for column, (label, path) in enumerate((("baseline", left), ("candidate", right))):
            with Image.open(path) as source:
                image = source.convert("RGB")
                image.thumbnail((cell_w, cell_h))
                x = column * cell_w + (cell_w - image.width) // 2
                sheet.paste(image, (x, y + (cell_h - image.height) // 2))
            draw.text(
                (column * cell_w + 5, y + cell_h + 4),
                f"{scene_id} · {label}",
                fill="black",
                font=font,
            )
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output)
    return len(rows)


def write_comparison(
    baseline_root: Path,
    candidate_root: Path,
    output_dir: Path,
    *,
    baseline_certifications: Path | None = None,
    candidate_certifications: Path | None = None,
) -> dict[str, Any]:
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite benchmark comparison: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    report = compare_batches(
        baseline_root,
        candidate_root,
        baseline_certifications=baseline_certifications,
        candidate_certifications=candidate_certifications,
    )
    sheet = output_dir / "render_quality_comparison.png"
    count = build_quality_contact_sheet(baseline_root, candidate_root, sheet)
    report["render_quality_contact_sheet"] = str(sheet.resolve()) if count else None
    report["render_quality_scene_count"] = count
    atomic_write_text(
        output_dir / "benchmark_comparison.json",
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return report
