from __future__ import annotations

from collections import Counter
from pathlib import Path

from packages.schemas.models import TaskRecord
from packages.task_catalog.html_import import load_survey_html

DEFAULT_SURVEY = (
    Path(__file__).resolve().parents[2] / "docs" / "人形任务三维度任务预览网页_20260731.html"
)


class TaskCatalog:
    def __init__(self, records: list[TaskRecord]) -> None:
        self._records = records

    @classmethod
    def from_default_survey(cls) -> TaskCatalog:
        return cls(load_survey_html(DEFAULT_SURVEY))

    @property
    def records(self) -> list[TaskRecord]:
        return list(self._records)

    def search(
        self,
        query: str = "",
        benchmark: str | None = None,
        category: str | None = None,
        tier: str | None = None,
        limit: int = 50,
    ) -> list[TaskRecord]:
        terms = [term.casefold() for term in query.split() if term]

        def score(record: TaskRecord) -> int | None:
            if benchmark and record.benchmark != benchmark:
                return None
            if category and record.category != category:
                return None
            if tier and record.tier != tier:
                return None
            haystack = " ".join(
                [record.name, record.description, record.benchmark, record.category, *record.tags]
            ).casefold()
            if not all(term in haystack for term in terms):
                return None
            return sum(4 if term in record.name.casefold() else 1 for term in terms)

        ranked = [
            (value, record) for record in self._records if (value := score(record)) is not None
        ]
        ranked.sort(key=lambda pair: (-pair[0], pair[1].record_id))
        return [record for _, record in ranked[:limit]]

    def stats(self) -> dict[str, object]:
        count = len(self._records)
        means = {
            "body": sum(item.difficulty.body for item in self._records) / count,
            "manipulation": sum(item.difficulty.manipulation for item in self._records) / count,
            "cognition": sum(item.difficulty.cognition for item in self._records) / count,
        }
        return {
            "total": count,
            "benchmarks": dict(Counter(item.benchmark for item in self._records)),
            "categories": dict(Counter(item.category for item in self._records)),
            "tiers": dict(Counter(item.tier for item in self._records)),
            "means": means,
        }
