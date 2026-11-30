from packages.providers.scenes.base import SceneProvider, SceneProviderRegistry
from packages.providers.scenes.metric_v2 import MetricV2Provider
from packages.providers.scenes.scenesmith_visual import (
    SCENESMITH_VISUAL_LAYERS,
    SceneSmithVisualProvider,
    VisualLayerDelta,
)


def default_scene_provider_registry() -> SceneProviderRegistry:
    return SceneProviderRegistry([MetricV2Provider()])


__all__ = [
    "MetricV2Provider",
    "SCENESMITH_VISUAL_LAYERS",
    "SceneProvider",
    "SceneProviderRegistry",
    "SceneSmithVisualProvider",
    "VisualLayerDelta",
    "default_scene_provider_registry",
]
