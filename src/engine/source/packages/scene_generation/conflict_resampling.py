from __future__ import annotations

import re
from collections import deque
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ConflictDiagnosis(BaseModel):
    """Bounded diagnosis used to preserve unaffected scene entities."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    reason: str
    directly_conflicting_entity_ids: list[str] = Field(default_factory=list)
    resample_entity_ids: list[str] = Field(default_factory=list)
    preserved_entity_ids: list[str] = Field(default_factory=list)
    fallback_full_resample: bool = False


def diagnose_conflict(
    reason: str,
    *,
    entity_ids: list[str],
    dependency_graph: dict[str, set[str]] | None = None,
) -> ConflictDiagnosis:
    """Find exact entity tokens and include only their downstream dependents.

    ``dependency_graph`` maps an entity to entities whose placement or diversity
    constraint depends on it.  If an error names no entity, the caller receives
    an explicit full-resample fallback instead of silently guessing a culprit.
    """

    known = list(dict.fromkeys(entity_ids))
    boundaries = {
        entity_id: re.compile(
            rf"(?<![A-Za-z0-9_]){re.escape(entity_id)}(?![A-Za-z0-9_])"
        )
        for entity_id in known
    }
    direct = [entity_id for entity_id in known if boundaries[entity_id].search(reason)]
    if not direct:
        return ConflictDiagnosis(
            reason=reason,
            directly_conflicting_entity_ids=[],
            resample_entity_ids=known,
            preserved_entity_ids=[],
            fallback_full_resample=True,
        )
    downstream = dependency_graph or {}
    closure = set(direct)
    queue = deque(direct)
    while queue:
        entity_id = queue.popleft()
        for dependent in sorted(downstream.get(entity_id, set())):
            if dependent in known and dependent not in closure:
                closure.add(dependent)
                queue.append(dependent)
    return ConflictDiagnosis(
        reason=reason,
        directly_conflicting_entity_ids=direct,
        resample_entity_ids=[entity_id for entity_id in known if entity_id in closure],
        preserved_entity_ids=[entity_id for entity_id in known if entity_id not in closure],
        fallback_full_resample=False,
    )
