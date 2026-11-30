from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from packages.asset_registry.ingestion import AssetSourceSpec, AssetStoreLayout, SourceAccess
from packages.core.contracts.providers import ProviderLock, ProviderRole


class AssetIngestionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    source_version: str
    source_license: str
    raw_root: str
    staged_root: str
    certified_root: str
    quarantine_root: str
    manifest_root: str
    artifact_count: int
    executable_without_human: bool
    blocking_reason: str | None = None


class AssetProvider(Protocol):
    provider_id: str

    def lock(self) -> ProviderLock: ...

    def ingestion_plan(self, layout: AssetStoreLayout) -> AssetIngestionPlan: ...


class SourceAssetProvider:
    """Adapter from a reviewed source manifest into the asset provider host."""

    def __init__(self, source: AssetSourceSpec) -> None:
        self.source = source
        self.provider_id = source.source_id

    @staticmethod
    def _implementation_sha256() -> str:
        path = Path(__file__).resolve().parents[2] / "asset_registry" / "ingestion.py"
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def lock(self) -> ProviderLock:
        return ProviderLock.create(
            provider_id=self.provider_id,
            role=ProviderRole.ASSET,
            version=self.source.version,
            implementation_sha256=self._implementation_sha256(),
            config={
                "source_url": self.source.source_url,
                "license_id": self.source.license_id,
                "license_url": self.source.license_url,
                "access": self.source.access.value,
                "artifact_ids": [item.artifact_id for item in self.source.artifacts],
            },
        )

    def ingestion_plan(self, layout: AssetStoreLayout) -> AssetIngestionPlan:
        version_parts = (self.source.source_id, self.source.version)
        human_required = self.source.access != SourceAccess.OPEN
        executable = (
            bool(self.source.artifacts)
            and (self.source.auto_download_allowed or human_required)
        )
        reason = None
        if not self.source.artifacts:
            reason = "no version-pinned artifact manifest"
        elif human_required:
            reason = "local authorization record required at execution time"
        elif not self.source.auto_download_allowed:
            reason = "source manifest has not enabled automated acquisition"
        return AssetIngestionPlan(
            source_id=self.source.source_id,
            source_version=self.source.version,
            source_license=self.source.license_id,
            raw_root=str(layout.raw.joinpath(*version_parts)),
            staged_root=str(layout.staged.joinpath(*version_parts)),
            certified_root=str(layout.certified.joinpath(*version_parts)),
            quarantine_root=str(layout.quarantine.joinpath(*version_parts)),
            manifest_root=str(layout.manifests.joinpath(*version_parts)),
            artifact_count=len(self.source.artifacts),
            executable_without_human=executable and not human_required,
            blocking_reason=reason,
        )


class AssetProviderRegistry:
    def __init__(self, providers: Iterable[AssetProvider] = ()) -> None:
        self._providers: dict[str, AssetProvider] = {}
        for provider in providers:
            self.register(provider)

    def register(self, provider: AssetProvider) -> None:
        if provider.provider_id in self._providers:
            raise ValueError(f"duplicate asset provider: {provider.provider_id}")
        self._providers[provider.provider_id] = provider

    def require(self, provider_id: str) -> AssetProvider:
        try:
            return self._providers[provider_id]
        except KeyError as error:
            raise KeyError(f"asset provider is not registered: {provider_id}") from error

    @property
    def provider_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers))
