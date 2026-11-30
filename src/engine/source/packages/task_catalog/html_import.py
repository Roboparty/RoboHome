from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal, cast

from packages.schemas.models import DifficultyVector, ReviewStatus, TaskRecord

TASK_DATA = re.compile(r"const TASKS = (\[.*?\]);\s*const state", re.DOTALL)


class CatalogImportError(ValueError):
    pass


def load_survey_html(path: Path) -> list[TaskRecord]:
    source = path.read_text(encoding="utf-8")
    match = TASK_DATA.search(source)
    if not match:
        raise CatalogImportError(f"TASKS JSON not found in {path}")
    raw: list[dict[str, Any]] = json.loads(match.group(1))
    return [_convert(item, path) for item in raw]


def _convert(item: dict[str, Any], path: Path) -> TaskRecord:
    tier_value = str(item["tier"]).split()[0]
    if tier_value not in {"L0", "L1", "L2", "L3"}:
        raise CatalogImportError(f"invalid tier for record {item.get('id')}: {tier_value}")
    tier = cast(Literal["L0", "L1", "L2", "L3"], tier_value)
    links = item.get("links", [])
    source_uri = links[0] if links else item.get("video") or None
    media_uri = item.get("image") or item.get("video") or None
    return TaskRecord(
        record_id=f"survey-{int(item['id']):03d}",
        name=str(item["name"]),
        description=str(item["description"]),
        benchmark=str(item["benchmark"]),
        category=str(item["category"]),
        difficulty=DifficultyVector(
            body=float(item["b"]) / 4.0,
            manipulation=float(item["i"]) / 4.0,
            cognition=float(item["h"]) / 4.0,
            body_reason=str(item["bReason"]),
            manipulation_reason=str(item["iReason"]),
            cognition_reason=str(item["hReason"]),
        ),
        tier=tier,
        source_uri=source_uri,
        media_uri=media_uri,
        review_status=ReviewStatus.REVIEWED,
        provenance={
            "source_file": path.name,
            "source_id": item["id"],
            "original_scores": {"B": item["b"], "I": item["i"], "H": item["h"]},
        },
        tags=[str(item["benchmark"]), str(item["category"])],
    )
