from pathlib import Path

from packages.asset_registry.ingestion import SourceRegistry
from packages.providers.assets.base import (
    AssetIngestionPlan,
    AssetProvider,
    AssetProviderRegistry,
    SourceAssetProvider,
)


def registry_from_source_manifest(path: Path) -> AssetProviderRegistry:
    sources = SourceRegistry.from_yaml(path)
    return AssetProviderRegistry(SourceAssetProvider(item) for item in sources.sources)


__all__ = [
    "AssetIngestionPlan",
    "AssetProvider",
    "AssetProviderRegistry",
    "SourceAssetProvider",
    "registry_from_source_manifest",
]
