from __future__ import annotations

from typing import Any


AUDIT_CONTRACT = {
    "room_size_and_occupancy": "room_geometry_audit",
    "aisle_visibility": "aisle_visual_audit",
    "emissive_and_real_lighting": "lighting_material_audit",
    "no_white_placeholder_panels": "placeholder_panel_audit",
    "required_pbr_bindings": "material_fidelity_audit",
}


def evaluate_visual_preflight(
    render_manifest: dict[str, Any], config: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Evaluate machine-authored final-frame facts before any vision-model call."""

    settings = config or {}
    required = bool(settings.get("required", False))
    checks: list[dict[str, Any]] = []
    for check_id, audit_key in AUDIT_CONTRACT.items():
        audit = render_manifest.get(audit_key)
        present = isinstance(audit, dict)
        passed = present and audit.get("passed") is True
        checks.append(
            {
                "check_id": check_id,
                "audit_key": audit_key,
                "present": present,
                "passed": passed if required else (passed or not present),
                "evidence": audit if present else {},
            }
        )
    failures = [item["check_id"] for item in checks if not item["passed"]]
    return {
        "schema_version": "1.0",
        "required": required,
        "source": "scenesmith/final_composed_critic_views/manifest.json",
        "checks": checks,
        "failures": failures,
        "passed": not failures,
    }
