from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field


class StrictPolicyModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TaskAgentPolicy(StrictPolicyModel):
    canonical_rooms: list[str] = Field(min_length=1)
    architectural_markers: set[str] = Field(default_factory=set)
    prompt_rules: list[str] = Field(default_factory=list)
    allow_region_entities: bool = False


class CategoryDimensionRule(StrictPolicyModel):
    maximum_short_axis_m: float | None = Field(default=None, gt=0)
    maximum_long_axis_m: float | None = Field(default=None, gt=0)
    maximum_volume_m3: float | None = Field(default=None, gt=0)


class CategoryIdentityRule(StrictPolicyModel):
    required_any: set[str] = Field(min_length=1)


GENERIC_CATEGORY_TERMS = {
    "asset",
    "fixture",
    "kitchen",
    "object",
    "room",
    # Location/mount qualifiers must not beat the semantic noun in a
    # category selector (for example, display vs. wall tile).
    "wall",
    "mounted",
}


def _selector_score(category_terms: set[str], selector: str) -> tuple[int, int, float]:
    selector_terms = set(selector.casefold().replace("-", " ").replace("_", " ").split())
    matches = category_terms & selector_terms
    if not matches:
        return (0, 0, 0.0)
    specific = len(matches - GENERIC_CATEGORY_TERMS)
    # A location or mount qualifier alone must not select a semantic rule.
    # For example, "wall-mounted display" must not inherit the backsplash
    # envelope merely because both categories contain "wall".
    if specific == 0:
        return (0, 0, 0.0)
    return (specific, len(matches), len(matches) / len(selector_terms))


class AssetRetrievalPolicy(StrictPolicyModel):
    default_source_priority: list[str] = Field(default_factory=list)
    category_source_priority: dict[str, list[str]] = Field(default_factory=dict)
    quality_scores: dict[str, int] = Field(default_factory=dict)
    preferred_source_bonus: int = 200
    default_source_bonus: int = 10
    max_candidates: int = Field(default=5, gt=0)
    prompt_candidates: int = Field(default=3, gt=0)
    exact_category_min_candidates: int = Field(default=3, gt=0)
    minimum_dimension_fit: float = Field(default=0.55, ge=0.0, le=1.0)
    minimum_dimension_fit_candidates: int = Field(default=3, gt=0)
    category_dimension_rules: dict[str, CategoryDimensionRule] = Field(default_factory=dict)
    category_identity_rules: dict[str, CategoryIdentityRule] = Field(default_factory=dict)

    def priorities_for(self, category: str) -> list[str]:
        category_terms = set(category.casefold().replace("-", " ").replace("_", " ").split())
        best_score = (0, 0, 0.0)
        best_sources: list[str] = []
        for selector, sources in self.category_source_priority.items():
            score = _selector_score(category_terms, selector)
            if score > best_score:
                best_score = score
                best_sources = sources
        return list(best_sources or self.default_source_priority)

    def dimension_rule_for(self, category: str) -> CategoryDimensionRule | None:
        category_terms = set(category.casefold().replace("-", " ").replace("_", " ").split())
        best_score = (0, 0, 0.0)
        best_rule: CategoryDimensionRule | None = None
        for selector, rule in self.category_dimension_rules.items():
            score = _selector_score(category_terms, selector)
            if score > best_score:
                best_score = score
                best_rule = rule
        return best_rule

    def identity_rule_for(self, category: str) -> CategoryIdentityRule | None:
        category_terms = set(category.casefold().replace("-", " ").replace("_", " ").split())
        best_score = (0, 0, 0.0)
        best_rule: CategoryIdentityRule | None = None
        for selector, rule in self.category_identity_rules.items():
            score = _selector_score(category_terms, selector)
            if score > best_score:
                best_score = score
                best_rule = rule
        return best_rule


class ScenePromptPolicy(StrictPolicyModel):
    headline: str
    minimum_corridor_width_m: float = Field(default=1.2, gt=0)
    constraints: list[str] = Field(default_factory=list)


class GenerationPolicy(StrictPolicyModel):
    schema_version: str
    task_agent: TaskAgentPolicy
    asset_retrieval: AssetRetrievalPolicy
    scene_prompt: ScenePromptPolicy


DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[2] / "configs" / "generation_policy.yaml"


@lru_cache(maxsize=8)
def _load_cached(path: str) -> GenerationPolicy:
    policy_path = Path(path)
    if not policy_path.is_file():
        raise FileNotFoundError(policy_path)
    payload = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
    return GenerationPolicy.model_validate(payload)


def load_generation_policy(path: Path | None = None) -> GenerationPolicy:
    selected = path or Path(os.environ.get("RHG_GENERATION_POLICY", DEFAULT_POLICY_PATH))
    return _load_cached(str(selected.expanduser().resolve()))
