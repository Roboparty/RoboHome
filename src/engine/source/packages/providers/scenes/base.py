from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from packages.core.contracts import ProviderLock
from packages.scene_generation.metric_layout import MetricLayoutSpec


class SceneProvider(Protocol):
    provider_id: str
    version: str

    def lock(self, layout: MetricLayoutSpec, config: dict[str, object]) -> ProviderLock: ...


class SceneProviderRegistry:
    """Explicit provider registry; it never retries with another provider."""

    def __init__(self, providers: Iterable[SceneProvider] = ()) -> None:
        self._providers: dict[str, SceneProvider] = {}
        for provider in providers:
            self.register(provider)

    def register(self, provider: SceneProvider) -> None:
        if provider.provider_id == "auto":
            raise ValueError("auto is a selection mode, not a provider")
        if provider.provider_id in self._providers:
            raise ValueError(f"duplicate scene provider: {provider.provider_id}")
        self._providers[provider.provider_id] = provider

    def require(self, provider_id: str = "metric_v2") -> SceneProvider:
        if provider_id == "auto":
            raise ValueError("provider must be explicitly resolved before production generation")
        try:
            return self._providers[provider_id]
        except KeyError as error:
            raise KeyError(f"scene provider is not registered: {provider_id}") from error

    @property
    def provider_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers))
