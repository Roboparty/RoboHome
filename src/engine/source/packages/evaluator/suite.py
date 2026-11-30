from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from packages.schemas.models import (
    BenchmarkSuiteManifest,
    EvaluationResult,
    SuiteEvaluationSummary,
)


def summarize_suite(root: Path, *, require_complete: bool = True) -> SuiteEvaluationSummary:
    manifest = BenchmarkSuiteManifest.model_validate_json(
        (root / "manifests" / "suite.json").read_text(encoding="utf-8")
    )
    results: dict[str, EvaluationResult] = {}
    missing = []
    for episode in manifest.episodes:
        result_path = root / "episodes" / episode.episode_id / "results" / "evaluation.json"
        if not result_path.is_file():
            missing.append(episode.episode_id)
            continue
        results[episode.episode_id] = EvaluationResult.model_validate_json(
            result_path.read_text(encoding="utf-8")
        )
    if require_complete and missing:
        raise FileNotFoundError(f"suite is missing {len(missing)} evaluation results")

    family_success: dict[str, list[bool]] = defaultdict(list)
    atomic_families: set[str] = set()
    extension_ids: list[str] = []
    for episode in manifest.episodes:
        result = results.get(episode.episode_id)
        if result is None:
            continue
        family_success[episode.task_family].append(result.success)
        if episode.level == "EXTENSION":
            extension_ids.append(episode.episode_id)
        else:
            atomic_families.add(episode.task_family)
    rates = {family: sum(values) / len(values) for family, values in sorted(family_success.items())}
    atomic_rates = [rates[family] for family in sorted(atomic_families)]
    extension_results = [results[episode_id] for episode_id in extension_ids]
    evaluated = list(results.values())
    successes = sum(result.success for result in evaluated)
    return SuiteEvaluationSummary(
        suite_id=manifest.suite_id,
        episode_count=len(manifest.episodes),
        successful_episodes=successes,
        success_rate=successes / len(evaluated) if evaluated else 0.0,
        atomic_macro_success_rate=(sum(atomic_rates) / len(atomic_rates) if atomic_rates else 0.0),
        extension_success_rate=(
            sum(result.success for result in extension_results) / len(extension_results)
            if extension_results
            else 0.0
        ),
        mean_stage_progress=(
            sum(result.stage_progress for result in evaluated) / len(evaluated)
            if evaluated
            else 0.0
        ),
        safety_failure_count=sum(bool(result.safety_events) for result in evaluated),
        task_family_success_rates=rates,
        missing_episode_ids=missing,
    )
