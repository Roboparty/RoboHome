from __future__ import annotations

import hashlib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.core.contracts import ProviderLock, ProviderRole, canonical_sha256

SCENESMITH_VISUAL_LAYERS = {"materials", "wallpaper", "lighting", "decor", "exterior"}


class VisualLayerDelta(BaseModel):
    """Hash evidence proving that a visual pass did not mutate geometry truth."""

    model_config = ConfigDict(extra="forbid")

    touched_layers: set[str] = Field(default_factory=set)
    metric_layout_sha256_before: str = Field(pattern=r"^[0-9a-f]{64}$")
    metric_layout_sha256_after: str = Field(pattern=r"^[0-9a-f]{64}$")
    task_spec_sha256_before: str = Field(pattern=r"^[0-9a-f]{64}$")
    task_spec_sha256_after: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation_envelopes_sha256_before: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation_envelopes_sha256_after: str = Field(pattern=r"^[0-9a-f]{64}$")
    robot_start_sha256_before: str = Field(pattern=r"^[0-9a-f]{64}$")
    robot_start_sha256_after: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def preserve_locked_truth(self) -> VisualLayerDelta:
        forbidden = self.touched_layers - SCENESMITH_VISUAL_LAYERS
        if forbidden:
            raise ValueError(f"visual delta touches locked layers: {sorted(forbidden)}")
        pairs = (
            (self.metric_layout_sha256_before, self.metric_layout_sha256_after, "layout"),
            (self.task_spec_sha256_before, self.task_spec_sha256_after, "task"),
            (
                self.operation_envelopes_sha256_before,
                self.operation_envelopes_sha256_after,
                "operation envelopes",
            ),
            (self.robot_start_sha256_before, self.robot_start_sha256_after, "robot start"),
        )
        changed = [label for before, after, label in pairs if before != after]
        if changed:
            raise ValueError(f"visual provider changed locked truth: {changed}")
        return self


class SceneSmithVisualProvider:
    provider_id = "scenesmith_visual"
    version = "1.0"

    @staticmethod
    def _implementation_sha256() -> str:
        source = Path(__file__).resolve().parents[2] / "adapters" / "scenesmith.py"
        return hashlib.sha256(source.read_bytes()).hexdigest()

    def lock(
        self,
        geometry_lock: ProviderLock,
        config: dict[str, object],
        *,
        allowed_layers: set[str] | None = None,
    ) -> ProviderLock:
        if geometry_lock.provider_id != "metric_v2" or geometry_lock.role != ProviderRole.GEOMETRY:
            raise ValueError("SceneSmith visual provider requires a Metric V2 geometry lock")
        selected_layers = allowed_layers or set(SCENESMITH_VISUAL_LAYERS)
        forbidden = selected_layers - SCENESMITH_VISUAL_LAYERS
        if forbidden:
            raise ValueError(f"SceneSmith visual layers are forbidden: {sorted(forbidden)}")
        layout_hash = geometry_lock.config.get("metric_layout_sha256")
        if not isinstance(layout_hash, str):
            raise ValueError("Metric V2 lock is missing metric_layout_sha256")
        selected = {**config, "geometry_provider_lock_sha256": canonical_sha256(
            geometry_lock.model_dump(mode="json")
        )}
        return ProviderLock.create(
            provider_id=self.provider_id,
            role=ProviderRole.VISUAL,
            version=self.version,
            implementation_sha256=self._implementation_sha256(),
            config=selected,
            allowed_layers=selected_layers,
            locked_geometry_sha256=layout_hash,
        )
