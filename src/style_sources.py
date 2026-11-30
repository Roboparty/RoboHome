"""Resolve configurable full appearance data without probing NFS in the caller."""
import rhg_paths
import json
import os
from pathlib import Path


def resolve_appearance_index(runtime=None, explicit=None, config=None):
    value=explicit or (runtime or {}).get('appearance_index') or os.environ.get('RHG_APPEARANCE_INDEX')
    if not value:
        path=Path(config or Path(__file__).parent/'input/style_sources.json')
        settings=json.loads(path.read_text())
        if settings.get('schema')!='rhg.style_sources.v1':raise ValueError('Invalid style source configuration')
        value=settings.get('appearance_index')
    if not isinstance(value,(str,Path)) or not str(value).strip():
        raise ValueError('Configure the complete source appearance index')
    # All remote existence/identity checks run in the bounded retrieval worker.
    return str(Path(rhg_paths.resolve(value)).absolute())
