from __future__ import annotations

import re
from typing import Any

_GENERIC_TOKENS = {
    "asset",
    "context",
    "item",
    "object",
    "office",
    "source",
    "target",
}


def _tokens(value: object) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", str(value).casefold().replace("_", " "))
        if token not in _GENERIC_TOKENS and len(token) > 2
    }


def resolve_task_entity_aliases(
    descriptions: list[str],
    short_names: list[str],
    selections: dict[str, list[dict[str, Any]]],
    context_config: dict[str, Any] | None = None,
) -> list[str | None]:
    """Resolve Agent-renamed objects to unique declarative task entity IDs.

    A result is accepted only when one task entity has a strictly better token overlap.
    Ambiguous names such as ``office desk`` therefore remain on the normal retrieval path.
    """
    aliases: dict[str, tuple[set[str], set[str]]] = {}
    for entity_id, candidates in selections.items():
        if not isinstance(entity_id, str):
            continue
        record = candidates[0] if candidates and isinstance(candidates[0], dict) else {}
        identity_tokens = set().union(
            _tokens(entity_id),
            _tokens(record.get("normalized_category", "")),
            _tokens(record.get("category", "")),
        )
        descriptive_tokens = set().union(
            identity_tokens,
            _tokens(record.get("name", "")),
            _tokens(record.get("display_name", "")),
        )
        aliases[entity_id] = identity_tokens, descriptive_tokens

    resolved: list[str | None] = []
    for description, short_name in zip(descriptions, short_names, strict=True):
        name_query = _tokens(short_name)
        description_query = _tokens(description)
        ranked = sorted(
            (
                (
                    1000 * len(name_query & identity_tokens)
                    + 100 * len(description_query & identity_tokens)
                    + 10 * len(name_query & descriptive_tokens)
                    + len(description_query & descriptive_tokens),
                    entity_id,
                )
                for entity_id, (identity_tokens, descriptive_tokens) in aliases.items()
                if (name_query | description_query) & identity_tokens
            ),
            reverse=True,
        )
        if not ranked or (len(ranked) > 1 and ranked[0][0] == ranked[1][0]):
            resolved.append(None)
            continue
        resolved.append(ranked[0][1])
    return resolved


def resolve_task_asset_aliases(
    descriptions: list[str],
    short_names: list[str],
    selections: dict[str, list[dict[str, Any]]],
    context_config: dict[str, Any],
) -> list[str | None]:
    """Resolve task entities only when a declarative asset override exists."""

    overrides = context_config.get("task_asset_overrides") or {}
    if not isinstance(overrides, dict):
        return [None] * len(descriptions)
    entities = resolve_task_entity_aliases(
        descriptions,
        short_names,
        selections,
        context_config,
    )
    return [
        str(overrides[entity_id])
        if entity_id is not None and isinstance(overrides.get(entity_id), str)
        else None
        for entity_id in entities
    ]
