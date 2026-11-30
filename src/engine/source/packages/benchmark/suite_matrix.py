from __future__ import annotations

import hashlib

from packages.benchmark.request import BenchmarkSuiteBuildRequest
from packages.schemas.models import EpisodeVariantSpec


def expand_episode_matrix(request: BenchmarkSuiteBuildRequest) -> list[EpisodeVariantSpec]:
    episodes: list[EpisodeVariantSpec] = []
    for group in request.episode_groups:
        for variant_set in group.variant_sets:
            for condition in variant_set.conditions:
                episodes.append(
                    _episode(
                        request,
                        group.group_id,
                        group.template,
                        variant_set.label,
                        condition,
                        dict(variant_set.constants),
                    )
                )
            for factor in variant_set.factors:
                labels = factor.labels or _value_labels(len(factor.values))
                if len(labels) != len(factor.values):
                    raise ValueError(
                        f"factor {factor.name} labels and values must have equal length"
                    )
                for endpoint, value in zip(labels, factor.values, strict=True):
                    episodes.append(
                        _episode(
                            request,
                            group.group_id,
                            group.template,
                            variant_set.label,
                            f"{factor.name}_{endpoint}",
                            {**variant_set.constants, factor.name: value},
                        )
                    )
    ids = [episode.episode_id for episode in episodes]
    if len(ids) != len(set(ids)):
        raise ValueError("expanded suite contains duplicate episode IDs")
    return episodes


def _episode(
    request: BenchmarkSuiteBuildRequest,
    task_family: str,
    template_name: str,
    level: str,
    condition: str,
    factor_values: dict[str, str | int | float | bool],
) -> EpisodeVariantSpec:
    slug = condition.casefold().replace(" ", "_").replace("-", "_")
    episode_id = f"{task_family.casefold()}-{level.casefold()}-{slug}"
    digest = hashlib.sha256(f"{request.seed}:{episode_id}".encode()).digest()
    seed = int.from_bytes(digest[:4], "big")
    root = f"episodes/{episode_id}"
    return EpisodeVariantSpec(
        episode_id=episode_id,
        task_family=task_family,
        template_name=template_name,
        level=level,
        condition=condition,
        seed=seed,
        factor_values=factor_values,
        task_uri=f"{root}/manifests/task.json",
        root_usd_uri=f"{root}/root.usda",
        evaluator_uri=f"{root}/manifests/evaluator.json",
    )


def _value_labels(count: int) -> list[str]:
    if count == 2:
        return ["low", "high"]
    return [f"case_{index:02d}" for index in range(1, count + 1)]
