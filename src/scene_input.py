"""Text-driven requirements and reproducible RPLAN floorplan selection."""
from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any


# Bundled hand-authored demo floor plans (no third-party data); used when RHG_RPLAN_SEEDS is unset.
DEFAULT_FLOORPLAN_LIBRARY = Path(__file__).resolve().parent / "engine/source/configs/floorplans/demo_floorplans.json"


_NUMBER = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}
_ROOM_ALIASES = {
    "bedroom": ("卧室", "bedroom", "bedrooms"),
    "living_room": ("客厅", "起居室", "living room", "living"),
    "dining_room": ("餐厅", "dining room", "dining"),
    "kitchen": ("厨房", "kitchen"),
    "bathroom": ("卫生间", "洗手间", "浴室", "厕所", "bathroom", "bathrooms"),
    "study": ("书房", "study", "office"),
    "balcony": ("阳台", "balcony"),
    "hallway": ("走廊", "过道", "hallway"),
}
_NEGATION = re.compile(r"(?:不需要|不必|不要|无需|没有|不带|不含|without|no)\s*$", re.I)


def _number(token: str) -> int:
    if token.isdigit():
        return int(token)
    if token == "十":
        return 10
    if len(token) == 2 and token[0] == "十" and token[1] in _NUMBER:
        return 10 + _NUMBER[token[1]]
    if len(token) == 2 and token[1] == "十" and token[0] in _NUMBER:
        return _NUMBER[token[0]] * 10
    return _NUMBER[token]


def parse_text_requirements(description: str | None) -> dict[str, Any]:
    """Extract only explicit room constraints; unsupported prose is not scored."""
    text = (description or "").strip()
    result: dict[str, Any] = {
        "bedroom_count": None,
        "required_room_types": [],
        "room_counts": {},
        "source_text": text,
    }
    if not text:
        return result

    bedroom_count = re.search(
        r"([一二两三四五六七八九十\d]+)\s*(?:个?\s*)?(?:卧室|室)|"
        r"\b(\d+)\s+bedrooms?\b",
        text,
        re.I,
    )
    if bedroom_count:
        token = next(group for group in bedroom_count.groups() if group is not None)
        result["bedroom_count"] = _number(token)

    required: set[str] = set()
    counts: dict[str, int] = {}
    for room_type, aliases in _ROOM_ALIASES.items():
        for alias in aliases:
            for match in re.finditer(re.escape(alias), text, re.I):
                if _NEGATION.search(text[max(0, match.start() - 8):match.start()]):
                    continue
                if room_type == "bedroom" and result["bedroom_count"] is not None:
                    continue
                required.add(room_type)
                prefix = text[max(0, match.start() - 5):match.start()]
                count_match = re.search(r"([一二两三四五六七八九十\d]+)\s*(?:个|间)?\s*$", prefix)
                if count_match:
                    counts[room_type] = max(counts.get(room_type, 0), _number(count_match.group(1)))
    result["required_room_types"] = sorted(required)
    result["room_counts"] = counts
    return result


def _room_kind(room: dict[str, Any]) -> str:
    room_type = str(room.get("room_type", "")).casefold()
    room_id = str(room.get("room_id", "")).casefold()
    if "bedroom" in room_type or "bedroom" in room_id:
        return "bedroom"
    if room_type in {"living", "living_room", "family_room"}:
        return "living_room"
    if room_type in {"dining", "dining_room"}:
        return "dining_room"
    if room_type in {"bath", "bathroom", "toilet"}:
        return "bathroom"
    if room_type in {"kitchen", "study", "office", "balcony", "hallway", "corridor"}:
        return room_type
    return room_type


def plan_matches_requirements(plan: dict[str, Any], requirements: dict[str, Any]) -> bool:
    rooms = plan.get("rooms")
    if not isinstance(rooms, list):
        return False
    counts: dict[str, int] = {}
    for room in rooms:
        if isinstance(room, dict):
            kind = _room_kind(room)
            counts[kind] = counts.get(kind, 0) + 1
    expected_bedrooms = requirements.get("bedroom_count")
    if expected_bedrooms is not None and counts.get("bedroom", 0) != expected_bedrooms:
        return False
    if any(counts.get(kind, 0) < minimum
           for kind, minimum in requirements.get("room_counts", {}).items()):
        return False
    return set(requirements.get("required_room_types", ())) <= counts.keys()


def select_rplan(
    corpus_path: str | Path,
    description: str | None,
    *,
    seed: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    path = Path(corpus_path)
    if not path.is_file():
        raise FileNotFoundError(
            f"Floor-plan library not found: {path}. Set RHG_RPLAN_SEEDS to a library JSON "
            f"(build one from RPLAN with tools/rplan_library/, see its README), unset it to use the bundled "
            f"demo library {DEFAULT_FLOORPLAN_LIBRARY}, or pass --floorplan-image to build-shell.")
    data = json.loads(path.read_text(encoding="utf-8"))
    plans = data.get("plans") if isinstance(data, dict) else None
    if not isinstance(plans, list) or not plans:
        raise ValueError(f"Floor-plan library has no plans list: {path}")
    requirements = parse_text_requirements(description)
    candidates = [
        (index, plan) for index, plan in enumerate(plans)
        if isinstance(plan, dict) and plan_matches_requirements(plan, requirements)
    ]
    if not candidates:
        raise ValueError(
            "No floor plan in the library satisfies the explicit room requirements "
            f"(corpus={path}, plans={len(plans)}, requirements="
            f"{json.dumps(requirements, ensure_ascii=False, sort_keys=True)}). "
            "Point RHG_RPLAN_SEEDS at a larger library (e.g. one converted from RPLAN) or relax the description."
        )
    selected_index, selected = random.Random(seed).choice(candidates)
    report = {
        "schema": "robohousegen.input_selection.v1",
        "input_kind": "text" if (description or "").strip() else "random",
        "seed": seed,
        "corpus": str(path.resolve()),
        "corpus_plan_count": len(plans),
        "candidate_count": len(candidates),
        "selected_index": selected_index,
        "selected_plan_id": selected.get("plan_id"),
        "requirements": requirements,
        "selection_policy": "uniform_random_among_matching_plans",
    }
    return selected, report
