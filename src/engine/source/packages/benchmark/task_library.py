from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from packages.benchmark.request import BenchmarkSuiteBuildRequest
from packages.schemas.models import EpisodeVariantSpec, TaskSpec

_TOKEN = re.compile(r"^\$\{([a-zA-Z0-9_.-]+)\}$")


class TaskTemplateEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: dict[str, Any]
    factor_bindings: dict[str, list[str]] = Field(default_factory=dict)
    scene_factor_bindings: dict[str, list[dict[str, str]]] = Field(default_factory=dict)
    condition_overlays: dict[str, dict[str, Any]] = Field(default_factory=dict)


class TaskTemplateLibrary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    templates: dict[str, TaskTemplateEntry]

    @classmethod
    def from_file(cls, path: Path) -> TaskTemplateLibrary:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(payload)

    def instantiate(
        self,
        request: BenchmarkSuiteBuildRequest,
        variant: EpisodeVariantSpec,
    ) -> TaskSpec:
        template_name = variant.template_name
        try:
            entry = self.templates[template_name]
        except KeyError as error:
            raise ValueError(f"task library has no template {template_name!r}") from error

        payload = copy.deepcopy(entry.task)
        context: dict[str, Any] = {
            "episode_id": variant.episode_id,
            "family_id": variant.task_family,
            "level": variant.level,
            "condition": variant.condition,
            "seed": variant.seed,
            "robot": request.robot,
            **variant.factor_values,
        }
        payload = _render(payload, context)
        overlay = entry.condition_overlays.get(variant.condition)
        if overlay:
            payload = _deep_merge(payload, _render(copy.deepcopy(overlay), context))
        for factor_name, value in variant.factor_values.items():
            for pointer in entry.factor_bindings.get(factor_name, []):
                _set_json_pointer(payload, pointer, value)

        payload["task_id"] = f"task-{variant.episode_id}"
        payload["random_seed"] = variant.seed
        payload["parameters"] = dict(variant.factor_values)
        scene_overrides = []
        for factor_name, value in variant.factor_values.items():
            for binding in entry.scene_factor_bindings.get(factor_name, []):
                scene_overrides.append({**binding, "factor": factor_name, "value": value})
        payload.setdefault("metadata", {})["scene_overrides"] = scene_overrides
        plan = payload.setdefault("plan", {})
        plan["plan_id"] = f"plan-{variant.episode_id}"
        return TaskSpec.model_validate(payload)


def load_suite_task_library(
    suite_path: Path, request: BenchmarkSuiteBuildRequest
) -> TaskTemplateLibrary:
    declared = Path(request.task_library)
    path = declared if declared.is_absolute() else suite_path.parent / declared
    return TaskTemplateLibrary.from_file(path.resolve())


def _render(value: Any, context: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        return {key: _render(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [_render(item, context) for item in value]
    if not isinstance(value, str):
        return value
    exact = _TOKEN.fullmatch(value)
    if exact:
        return _lookup(context, exact.group(1))
    for token in re.findall(r"\$\{([a-zA-Z0-9_.-]+)\}", value):
        value = value.replace(f"${{{token}}}", str(_lookup(context, token)))
    return value


def _lookup(context: dict[str, Any], name: str) -> Any:
    if name not in context:
        raise ValueError(f"task template references missing value {name!r}")
    return context[name]


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _set_json_pointer(payload: dict[str, Any], pointer: str, value: Any) -> None:
    if not pointer.startswith("/"):
        raise ValueError(f"JSON pointer must start with '/': {pointer}")
    parts = [part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/")]
    target: Any = payload
    for part in parts[:-1]:
        target = target[int(part)] if isinstance(target, list) else target[part]
    leaf = parts[-1]
    if isinstance(target, list):
        target[int(leaf)] = value
    else:
        target[leaf] = value
