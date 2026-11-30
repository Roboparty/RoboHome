from __future__ import annotations

import hashlib
from pathlib import Path

from packages.core.contracts import ProviderLock, ProviderRole, canonical_sha256
from packages.scene_generation.metric_layout import MetricLayoutSpec
from packages.scene_generation.multi_room import MultiRoomMetricLayoutSpec


class MetricV2Provider:
    """Formal wrapper around the existing MetricLayoutSpec compiler truth."""

    provider_id = "metric_v2"
    version = "3.0"

    @staticmethod
    def _implementation_sha256() -> str:
        root = Path(__file__).resolve().parents[2] / "scene_generation"
        digest = hashlib.sha256()
        for source in (root / "metric_layout.py", root / "multi_room.py"):
            digest.update(source.name.encode("utf-8"))
            digest.update(source.read_bytes())
        return digest.hexdigest()

    def lock(
        self,
        layout: MetricLayoutSpec | MultiRoomMetricLayoutSpec,
        config: dict[str, object],
    ) -> ProviderLock:
        layout_hash = canonical_sha256(layout.model_dump(mode="json"))
        selected = {
            **config,
            "metric_layout_sha256": layout_hash,
            "metric_layout_schema_version": layout.schema_version,
            "topology_kind": (
                "multi_room" if isinstance(layout, MultiRoomMetricLayoutSpec) else "single_room"
            ),
        }
        return ProviderLock.create(
            provider_id=self.provider_id,
            role=ProviderRole.GEOMETRY,
            version=self.version,
            implementation_sha256=self._implementation_sha256(),
            config=selected,
            allowed_layers={
                "architecture",
                "furniture",
                "task",
                "semantics",
                "physics_overrides",
            },
        )
