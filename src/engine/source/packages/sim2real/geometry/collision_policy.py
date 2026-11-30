"""Distinguish authored planning overlays from physical collision geometry."""

PLANNING_ONLY_KIND = "door_swing_keepout_v9"
RESERVED_NAME_PREFIX = "door_swing_keepout__"


def classify_collision_mesh(name, kind, *, hidden_render=False, hidden_viewport=False,
                            delivery_visual_only=False):
    if name.startswith(RESERVED_NAME_PREFIX) and kind != PLANNING_ONLY_KIND:
        raise ValueError("Reserved planning keepout name has unexpected kind: "+repr((name, kind)))
    if delivery_visual_only:
        return {"name": name, "kind": kind,
                "hidden_render": bool(hidden_render), "hidden_viewport": bool(hidden_viewport),
                "include_in_physical_collision": False,
                "reason": "delivery_visual_only_presentation_backdrop"}
    planning_only = kind == PLANNING_ONLY_KIND
    return {"name": name, "kind": kind,
            "hidden_render": bool(hidden_render), "hidden_viewport": bool(hidden_viewport),
            "include_in_physical_collision": not planning_only,
            "reason": "authored_planning_only_door_swing_region" if planning_only else "physical_mesh_retained"}

