"""Select a supported asset index schema before executing any asset query."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any


REQUIRED_COLUMNS = {
    "assets": {
        "asset_id", "asset_kind", "normalized_category", "source",
        "admission_status", "dimensions_json", "dimension_confidence",
        "quality_tier", "record_json",
    },
    "asset_descriptors": {
        "asset_id", "asset_sha256", "source", "category", "support_type",
        "quality_overall", "canonical_path", "descriptor_json", "status",
    },
}


def open_asset_index_readonly_v17(index_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(Path(index_path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only=ON")
    return conn


def select_asset_index_adapter_v17(index_path: Path) -> dict[str, Any]:
    with closing(open_asset_index_readonly_v17(index_path)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing_columns = {}
        for table, required in REQUIRED_COLUMNS.items():
            if table not in tables:
                continue
            columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            missing = sorted(required - columns)
            if not missing:
                return {
                    "selected_adapter": table,
                    "index_path": str(index_path),
                    "tables": sorted(tables),
                    "missing_columns": missing_columns,
                }
            missing_columns[table] = missing
    raise RuntimeError(
        f"unsupported asset index schema: tables={sorted(tables)}, missing_columns={missing_columns}"
    )
