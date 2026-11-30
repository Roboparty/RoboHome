"""Multiprocessing bootstrap that preserves SceneSmith's bpy-first import order."""

import sys

# A spawned process inherits the parent's current sys.path.  Once bpy has been
# imported, that path contains Blender's internal ``scripts/modules`` directory;
# resolving ``bpy`` from there bypasses the wheel bootstrap which loads the
# native ``_bpy`` extension.  Remove only those generated internal entries so a
# clean spawned interpreter resolves the installed bpy wheel normally.
sys.path[:] = [
    entry
    for entry in sys.path
    if not (
        "/site-packages/bpy/" in entry.replace("\\", "/")
        and "/scripts/" in entry.replace("\\", "/")
    )
]

try:
    import bpy  # type: ignore[import-not-found]  # noqa: F401
except ModuleNotFoundError as error:
    if error.name != "bpy":
        raise
