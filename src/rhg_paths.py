"""Portable data roots. No filesystem probes and no implicit machine defaults.

Use resolve on JSON values (including dictionary keys) before consuming paths.
Provenance-only records can remain unexpanded until an explicit provenance audit.
External paths must be supplied explicitly through environment variables.
"""
from __future__ import annotations

import os
from pathlib import Path
import re

REPO_ROOT = Path(__file__).resolve().parent
# Compatibility names for the supported environment inputs; all require configuration.
LEGACY_DEFAULTS = {
    'RHG_LIBRARY_ROOT': None,
    'RHG_ASSET_AUDIT_ROOT': None,
    'RHG_FURNITURE_USABILITY_ROOT': None,
    'RHG_INCOMING_ASSET_ROOT': None,
    'RHG_ADMISSION_ROOT': None,
    'RHG_WINDOW_ASSET_ROOT': None,
    'RHG_FIXED_LAYOUT_ROOT': None,
    'RHG_RPLAN_ROOT': None,
    'RPLAN_MAT': None,
    'RHG_WORKSPACE_ROOT': None,
    # Keep the provenance key for environment filters, without a machine path.
    'RHG_LOCAL_REVIEW_ROOT': None,
    'RHG_INPUT_CACHE_ROOT': None,
    'RHG_NATIVE_TRANSFER_ROOT': None,
    'RHG_BLENDER': None,
    'RHG_KITCHEN_EVIDENCE_ROOT': None,
    'RHG_REPLICACAD_ROOT': None,
    'RHG_ARTIFACT_CACHE_ROOT': None,
    'RHG_STYLE_INDEX': None,
}
ROOT_DESCRIPTIONS = {
    'RHG_LIBRARY_ROOT': 'the asset_library directory (models and registry)',
    'RHG_ASSET_AUDIT_ROOT': 'the asset audit directory containing repairs/',
    'RHG_FURNITURE_USABILITY_ROOT': 'the furniture usability evidence directory',
    'RHG_INCOMING_ASSET_ROOT': 'the incoming source asset directory',
    'RHG_ADMISSION_ROOT': 'the admission/restoration baseline directory',
    'RHG_WINDOW_ASSET_ROOT': 'the window scenery source directory',
    'RHG_FIXED_LAYOUT_ROOT': 'the fixed-layout derivatives directory',
    'RHG_RPLAN_ROOT': 'the RPLAN source receipt directory',
    'RPLAN_MAT': 'the RPLAN data.mat file (needed only for conversion)',
    'RHG_WORKSPACE_ROOT': 'the optional external evaluation workspace directory',
    'RHG_LOCAL_REVIEW_ROOT': 'the optional source review directory',
    'RHG_INPUT_CACHE_ROOT': 'the optional input evidence cache directory',
    'RHG_NATIVE_TRANSFER_ROOT': 'the base directory of the native transfer inventory',
    'RHG_BLENDER': 'the Blender executable',
    'RHG_KITCHEN_EVIDENCE_ROOT': 'the kitchen source evidence directory',
    'RHG_REPLICACAD_ROOT': 'the separately installed ReplicaCAD dataset directory',
    'RHG_ARTIFACT_CACHE_ROOT': 'the prepared artifact cache directory',
    'RHG_STYLE_INDEX': 'the style membership JSON file',
}
ENVIRONMENT_KEYS = frozenset(LEGACY_DEFAULTS) | {'RHG_REPO_ROOT', 'RHG_PATHS_LEGACY_DEFAULTS',
                                                  'RHG_WINDOW_CURTAIN_ASSET'}
_VARIABLE = re.compile(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}')


def resolve(value):
    """Expand ${NAME} recursively, preserving exact path spelling and JSON types.

    Missing/empty variables raise ValueError. This function never checks whether
    paths exist. Non-path provenance should be resolved only when it is used.
    Dictionary keys are expanded as well (e.g. source_dependency_sha256).
    """
    if isinstance(value, str):
        def expand(match):
            name = match.group(1)
            result = os.environ.get(name)
            if not result and name == 'RHG_REPO_ROOT':
                result = str(REPO_ROOT)
            if not result:
                description = ROOT_DESCRIPTIONS.get(name, 'the required data path')
                raise ValueError(f'set {name} to {description} before using this path')
            return result
        return _VARIABLE.sub(expand, value)
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            expanded = resolve(key)
            if expanded in result:
                raise ValueError(f'Expanded path key collision: {expanded}')
            result[expanded] = resolve(item)
        return result
    if isinstance(value, list):
        return [resolve(item) for item in value]
    if isinstance(value, tuple):
        return tuple(resolve(item) for item in value)
    return value
