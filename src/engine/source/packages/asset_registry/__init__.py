from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from packages.asset_registry.models import RoboLabCatalogEntry
    from packages.asset_registry.repository import AssetRegistry

__all__ = ["AssetRegistry", "RoboLabCatalogEntry"]


def __getattr__(name: str) -> Any:
    if name == "AssetRegistry":
        from packages.asset_registry.repository import AssetRegistry

        return AssetRegistry
    if name == "RoboLabCatalogEntry":
        from packages.asset_registry.models import RoboLabCatalogEntry

        return RoboLabCatalogEntry
    raise AttributeError(name)
