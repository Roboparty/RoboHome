from __future__ import annotations


def choose_eevee_engine(available_engines) -> str:
    """Pick the newest available Eevee engine identifier for the current Blender build."""
    engines = {str(engine) for engine in available_engines}
    if "BLENDER_EEVEE_NEXT" in engines:
        return "BLENDER_EEVEE_NEXT"
    if "BLENDER_EEVEE" in engines:
        return "BLENDER_EEVEE"
    return "CYCLES"
