from __future__ import annotations

import json
from pathlib import Path

from packages.asset_registry.models import AssetCatalog, AssetRecord, RoboLabCatalogEntry


class AssetRegistry:
    def __init__(self, records: list[AssetRecord]) -> None:
        self.records = records

    @classmethod
    def from_manifest(cls, path: Path) -> AssetRegistry:
        catalog = AssetCatalog.model_validate_json(path.read_text(encoding="utf-8"))
        return cls(catalog.assets)

    def search(self, query: str, *, scoring_required: bool = False) -> list[AssetRecord]:
        terms = query.casefold().split()
        matches = []
        for record in self.records:
            if scoring_required and not record.scoring_allowed:
                continue
            text = " ".join(
                [record.asset_id, record.display_name, record.category, *record.tags]
            ).casefold()
            if all(term in text for term in terms):
                matches.append(record)
        return matches

    def to_json(self) -> str:
        return json.dumps(
            AssetCatalog(source="merged", assets=self.records).model_dump(mode="json"),
            indent=2,
            sort_keys=True,
        )

    def to_robolab_catalog(self) -> list[RoboLabCatalogEntry]:
        entries = [record.to_robolab_catalog_entry() for record in self.records]
        names = [entry.name for entry in entries]
        if len(names) != len(set(names)):
            raise ValueError("RoboLab scene names must be unique across the exported catalog")
        return entries
