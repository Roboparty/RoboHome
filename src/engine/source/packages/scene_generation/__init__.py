from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from packages.scene_generation.bundle_compiler import SceneBundleCompiler
    from packages.scene_generation.compiler import SceneRequestCompiler
    from packages.scene_generation.orchestrator import (
        GenerationBackend,
        SceneGenerationOrchestrator,
    )

__all__ = [
    "GenerationBackend",
    "SceneBundleCompiler",
    "SceneGenerationOrchestrator",
    "SceneRequestCompiler",
]


def __getattr__(name: str) -> object:
    """Keep public imports stable without loading GPU/runtime adapters eagerly."""

    if name == "SceneBundleCompiler":
        from packages.scene_generation.bundle_compiler import SceneBundleCompiler

        value = SceneBundleCompiler
    elif name == "SceneRequestCompiler":
        from packages.scene_generation.compiler import SceneRequestCompiler

        value = SceneRequestCompiler
    elif name in {"GenerationBackend", "SceneGenerationOrchestrator"}:
        from packages.scene_generation.orchestrator import (
            GenerationBackend,
            SceneGenerationOrchestrator,
        )

        value = {
            "GenerationBackend": GenerationBackend,
            "SceneGenerationOrchestrator": SceneGenerationOrchestrator,
        }[name]
    else:
        raise AttributeError(name)
    globals()[name] = value
    return value
