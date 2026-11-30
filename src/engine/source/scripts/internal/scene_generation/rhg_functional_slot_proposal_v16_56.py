from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any


FUNCTIONAL_SLOT_PROPOSAL_SCHEMA = "robohousegen.functional_slot_proposal.v16_56"
FUNCTIONAL_SLOT_PROPOSAL_REPORT_SCHEMA = "robohousegen.functional_slot_proposal_report.v16_56"
ROOM_TYPE_POLICY = "program_prior_not_spatial_partition"
SLOT_SEMANTIC_MODE = "functional_slot_proposal"
CONSTRAINT_SCOPE = "room_function_group"


def annotate_functional_slot_proposal(
    slot: dict[str, Any],
    *,
    source: str = "room_type_prior",
    optimization_stage: str = "pre_loss_candidate_slot",
) -> dict[str, Any]:
    """Mark a layout slot as a soft proposal, not a hard spatial zone."""
    out = dict(slot)
    group = out.get("group", out.get("semantic_group"))
    out["slot_semantic_mode"] = SLOT_SEMANTIC_MODE
    out["hard_functional_zone"] = False
    out["constraint_scope"] = CONSTRAINT_SCOPE
    out["room_type_policy"] = ROOM_TYPE_POLICY
    out["functional_slot_proposal_v16_56"] = {
        "schema": FUNCTIONAL_SLOT_PROPOSAL_SCHEMA,
        "source": source,
        "is_hard_zone": False,
        "room_type_policy": ROOM_TYPE_POLICY,
        "optimization_stage": optimization_stage,
        "constraint_scope": CONSTRAINT_SCOPE,
        "proposal_inputs": [
            "room_type",
            "room_geometry",
            "asset_program",
            "door_window_clearance",
            "support_relation",
            "orientation_semantics",
        ],
        "room_id": out.get("room_id"),
        "room_type": out.get("room_type"),
        "slot_id": out.get("slot_id"),
        "role": out.get("role"),
        "group": group,
    }
    return out


def annotate_functional_slot_proposals(
    slots: list[dict[str, Any]],
    *,
    source: str = "room_type_prior",
    optimization_stage: str = "pre_loss_candidate_slot",
) -> list[dict[str, Any]]:
    return [
        annotate_functional_slot_proposal(
            slot,
            source=source,
            optimization_stage=optimization_stage,
        )
        for slot in slots
    ]


def build_functional_slot_proposal_report(
    plan: dict[str, Any] | None,
    slots: list[dict[str, Any]],
) -> dict[str, Any]:
    room_types = {
        str(room.get("room_id")): str(room.get("room_type") or "")
        for room in (plan or {}).get("rooms", [])
        if room.get("room_id")
    }
    by_room: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"room_type": "", "slot_count": 0, "roles": [], "groups": []}
    )
    hard_zone_count = 0
    modes: Counter[str] = Counter()
    for slot in slots:
        room_id = str(slot.get("room_id") or "")
        proposal = slot.get("functional_slot_proposal_v16_56") or {}
        modes[str(slot.get("slot_semantic_mode") or "legacy")] += 1
        if slot.get("hard_functional_zone") is True or proposal.get("is_hard_zone") is True:
            hard_zone_count += 1
        entry = by_room[room_id]
        entry["room_type"] = str(slot.get("room_type") or room_types.get(room_id) or "")
        entry["slot_count"] += 1
        entry["roles"].append(str(slot.get("role") or ""))
        entry["groups"].append(str(slot.get("group", slot.get("semantic_group")) or ""))

    rooms = []
    for room_id, entry in sorted(by_room.items()):
        rooms.append(
            {
                "room_id": room_id,
                "room_type": entry["room_type"],
                "slot_count": entry["slot_count"],
                "roles": sorted(set(filter(None, entry["roles"]))),
                "groups": sorted(set(filter(None, entry["groups"]))),
            }
        )
    return {
        "schema": FUNCTIONAL_SLOT_PROPOSAL_REPORT_SCHEMA,
        "room_type_policy": ROOM_TYPE_POLICY,
        "constraint_scope": CONSTRAINT_SCOPE,
        "slot_count": len(slots),
        "hard_functional_zone_count": hard_zone_count,
        "slot_semantic_modes": dict(sorted(modes.items())),
        "rooms": rooms,
        "notes": [
            "room_type selects an asset program and priors; it is not treated as a fixed spatial functional partition",
            "slot coordinates remain candidates consumed by room/function-group constraint-first losses",
        ],
    }
