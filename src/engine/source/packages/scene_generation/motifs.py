from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely.geometry import Polygon  # type: ignore[import-untyped]

from packages.core.contracts.providers import canonical_sha256
from packages.core.files import atomic_write_text
from packages.scene_generation.metric_layout import MetricLayoutSpec
from packages.scene_generation.multi_room import MultiRoomMetricLayoutSpec
from packages.schemas.models import TaskSpec


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class MotifRelation(_StrictModel):
    subject_role: str
    relation: Literal[
        "near",
        "faces",
        "beside",
        "centered_on",
        "against_wall",
        "paired_with",
    ]
    object_role: str | None = None
    preferred_distance_m: tuple[float, float] | None = None
    preferred_angle_deg: tuple[float, float] | None = None
    weight: float = Field(default=1.0, gt=0.0)

    @model_validator(mode="after")
    def validate_ranges(self) -> MotifRelation:
        for value, label in (
            (self.preferred_distance_m, "distance"),
            (self.preferred_angle_deg, "angle"),
        ):
            if value is not None and (
                value[1] < value[0] or not all(math.isfinite(x) for x in value)
            ):
                raise ValueError(f"motif {label} range is invalid")
        if self.relation != "against_wall" and not self.object_role:
            raise ValueError(f"motif relation {self.relation} requires object_role")
        return self


class SceneMotif(_StrictModel):
    motif_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$")
    version: str
    room_types: set[str]
    activity: str
    required_roles: list[str] = Field(min_length=2)
    optional_roles: list[str] = Field(default_factory=list)
    relations: list[MotifRelation] = Field(min_length=1)
    source_datasets: set[str] = Field(default_factory=set)
    provenance: list[str] = Field(default_factory=list)


class MotifLibrary(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    motifs: list[SceneMotif]

    @model_validator(mode="after")
    def unique_ids(self) -> MotifLibrary:
        ids = [item.motif_id for item in self.motifs]
        if len(ids) != len(set(ids)):
            raise ValueError("motif IDs must be unique")
        return self

    @classmethod
    def from_yaml(cls, path: Path) -> MotifLibrary:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))

    def retrieve(
        self,
        *,
        room_type: str,
        entity_categories: set[str],
        limit: int = 5,
    ) -> list[SceneMotif]:
        normalized_room = room_type.casefold()
        normalized_entities = {item.casefold().replace("_", " ") for item in entity_categories}

        def evidence(motif: SceneMotif) -> tuple[float, int, bool]:
            room_match = normalized_room in {item.casefold() for item in motif.room_types}
            roles = {item.casefold().replace("_", " ") for item in motif.required_roles}
            matched_roles = len(roles & normalized_entities)
            coverage = matched_roles / max(1, len(roles))
            return coverage, matched_roles, room_match

        def score(motif: SceneMotif) -> tuple[float, str]:
            coverage, _matched_roles, room_match = evidence(motif)
            return (2.0 if room_match else 0.0) + coverage, motif.motif_id

        def eligible(motif: SceneMotif) -> bool:
            coverage, matched_roles, room_match = evidence(motif)
            # A room-name match alone is too weak: a kitchen task mentioning only a
            # table must not import an unrelated dining motif. Require two semantic
            # role matches (or complete coverage for a two-role motif) and use the
            # room type only for ranking those evidence-backed candidates.
            return matched_roles >= 2 and (coverage >= 0.5 or room_match)

        ranked = sorted(self.motifs, key=lambda item: (-score(item)[0], score(item)[1]))
        return [item for item in ranked if eligible(item)][:limit]


class ReferenceScene(_StrictModel):
    reference_id: str
    source: str
    source_version: str
    source_license: str
    source_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    room_type: str
    style_tags: set[str] = Field(default_factory=set)
    task_types: set[str] = Field(default_factory=set)
    room_dimensions_m: tuple[float, float, float]
    motif_ids: list[str] = Field(default_factory=list)
    relative_statistics: dict[str, float] = Field(default_factory=dict)
    quality: float = Field(default=0.5, ge=0.0, le=1.0)


class ReferenceSceneMemory:
    """Metadata-only retrieval memory; it carries no authoritative coordinates."""

    def __init__(self, references: list[ReferenceScene]) -> None:
        self.references = references

    @classmethod
    def from_jsonl(cls, path: Path) -> ReferenceSceneMemory:
        return cls(
            [
                ReferenceScene.model_validate_json(line)
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        )

    def retrieve(
        self,
        *,
        room_type: str,
        style_tags: set[str],
        task_type: str,
        room_dimensions_m: tuple[float, float, float],
        limit: int = 5,
    ) -> list[ReferenceScene]:
        target_volume = math.prod(room_dimensions_m)
        normalized_room = room_type.casefold()
        normalized_styles = {tag.casefold() for tag in style_tags}

        def score(item: ReferenceScene) -> tuple[float, str]:
            room_score = 2.0 if item.room_type.casefold() == normalized_room else 0.0
            style_score = len(
                {tag.casefold() for tag in item.style_tags} & normalized_styles
            ) / max(1, len(normalized_styles))
            task_score = 1.0 if task_type in item.task_types else 0.0
            volume_ratio = min(target_volume, math.prod(item.room_dimensions_m)) / max(
                target_volume, math.prod(item.room_dimensions_m)
            )
            total = room_score + style_score + task_score + volume_ratio + item.quality
            return total, item.reference_id

        def eligible(item: ReferenceScene) -> bool:
            return bool(
                item.room_type.casefold() == normalized_room
                or task_type in item.task_types
                or (
                    normalized_styles
                    and {tag.casefold() for tag in item.style_tags} & normalized_styles
                )
            )

        ranked = sorted(self.references, key=lambda item: (-score(item)[0], score(item)[1]))
        return [item for item in ranked if eligible(item)][:limit]


class SoftLayoutPrior(_StrictModel):
    prior_id: str
    source: Literal["motif", "reference"]
    relation: str
    subject_role: str
    object_role: str | None = None
    preferred_distance_m: tuple[float, float] | None = None
    preferred_angle_deg: tuple[float, float] | None = None
    weight: float = Field(gt=0.0)
    provenance: list[str] = Field(default_factory=list)


class LayeredScenePlan(_StrictModel):
    """Semantic plan around an immutable MetricLayoutSpec geometry truth."""

    schema_version: Literal["1.0"] = "1.0"
    task_id: str
    metric_layout_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    topology_layer: dict[str, Any]
    activity_zones: list[str]
    anchor_entities: list[str]
    motif_ids: list[str]
    secondary_entities: list[str]
    visual_layers: list[str]
    task_entities: list[str]
    robot_start_xy_m: tuple[float, float]
    hard_constraints: list[str]
    soft_priors: list[SoftLayoutPrior]
    reference_ids: list[str]
    geometry_mutations: Literal[0] = 0


def compile_layered_scene_plan(
    *,
    task: TaskSpec,
    metric_layout: MetricLayoutSpec | MultiRoomMetricLayoutSpec,
    motif_library: MotifLibrary,
    reference_memory: ReferenceSceneMemory | None = None,
    room_type: str | None = None,
    style_tags: set[str] | None = None,
    motif_limit: int = 5,
    reference_limit: int = 5,
) -> LayeredScenePlan:
    layout_before = canonical_sha256(metric_layout.model_dump(mode="json"))
    selected_room = room_type or task.required_rooms[0]
    selected_dimensions = metric_layout.room_dimensions_m
    if isinstance(metric_layout, MultiRoomMetricLayoutSpec):
        matches = [
            room for room in metric_layout.rooms if selected_room in {room.room_id, room.room_type}
        ]
        if not matches:
            raise ValueError(f"layered plan room is absent from layout: {selected_room}")
        selected_polygon = Polygon(matches[0].floor_polygon_xy_m)
        minimum_x, minimum_y, maximum_x, maximum_y = selected_polygon.bounds
        selected_dimensions = (
            maximum_x - minimum_x,
            maximum_y - minimum_y,
            matches[0].height_m,
        )
    categories = {entity.category for entity in task.entities}
    motifs = motif_library.retrieve(
        room_type=selected_room,
        entity_categories=categories,
        limit=motif_limit,
    )
    references = (
        reference_memory.retrieve(
            room_type=selected_room,
            style_tags=style_tags or set(),
            task_type=task.task_type,
            room_dimensions_m=selected_dimensions,
            limit=reference_limit,
        )
        if reference_memory is not None
        else []
    )
    priors = [
        SoftLayoutPrior(
            prior_id=f"motif.{motif.motif_id}.{index}",
            source="motif",
            relation=relation.relation,
            subject_role=relation.subject_role,
            object_role=relation.object_role,
            preferred_distance_m=relation.preferred_distance_m,
            preferred_angle_deg=relation.preferred_angle_deg,
            weight=relation.weight,
            provenance=motif.provenance,
        )
        for motif in motifs
        for index, relation in enumerate(motif.relations)
    ]
    for reference in references:
        for relation, value in sorted(reference.relative_statistics.items()):
            priors.append(
                SoftLayoutPrior(
                    prior_id=f"reference.{reference.reference_id}.{relation}",
                    source="reference",
                    relation=relation,
                    subject_role="retrieved_scene_role",
                    weight=max(0.01, reference.quality),
                    provenance=[
                        f"{reference.source}@{reference.source_version}",
                        reference.source_license,
                        reference.source_hash,
                        f"statistic={value}",
                    ],
                )
            )
    layout_after = canonical_sha256(metric_layout.model_dump(mode="json"))
    if layout_before != layout_after:
        raise RuntimeError("motif/reference planning mutated MetricLayoutSpec")
    anchors = [
        entity.entity_id for entity in task.entities if entity.role in {"BACKGROUND", "TARGET"}
    ]
    secondary = [entity.entity_id for entity in task.entities if entity.role == "CONTEXT"]
    task_entities = [
        entity.entity_id
        for entity in task.entities
        if entity.role in {"MANIPULATED", "TARGET", "REGION"}
    ]
    topology_layer: dict[str, Any]
    if isinstance(metric_layout, MultiRoomMetricLayoutSpec):
        topology_layer = {
            "kind": "multi_room",
            "rooms": [
                {
                    "room_id": room.room_id,
                    "room_type": room.room_type,
                    "floor_polygon_xy_m": room.floor_polygon_xy_m,
                    "height_m": room.height_m,
                }
                for room in metric_layout.rooms
            ],
            "portals": [
                {
                    "portal_id": portal.portal_id,
                    "kind": portal.kind,
                    "room_a_id": portal.room_a_id,
                    "room_b_id": portal.room_b_id,
                    "clear_width_m": portal.clear_width_m,
                }
                for portal in metric_layout.portals
            ],
            "route_room_ids": metric_layout.route_room_ids,
            "route_portal_ids": metric_layout.route_portal_ids,
        }
    else:
        topology_layer = {
            "kind": "single_room",
            "room_dimensions_m": metric_layout.room_dimensions_m,
            "room_polygon_mode": metric_layout.room_polygon_mode,
            "opening_keep_out_ids": [item.region_id for item in metric_layout.keep_out_regions],
        }
    return LayeredScenePlan(
        task_id=task.task_id,
        metric_layout_sha256=layout_before,
        topology_layer=topology_layer,
        activity_zones=[zone.zone_id for zone in metric_layout.zones],
        anchor_entities=anchors,
        motif_ids=[motif.motif_id for motif in motifs],
        secondary_entities=secondary,
        visual_layers=["materials", "wallpaper", "lighting", "decor", "exterior"],
        task_entities=task_entities,
        robot_start_xy_m=metric_layout.robot_start_xy_m,
        hard_constraints=[
            "collision_free",
            "route_clearance",
            "door_sweep_clear",
            "support_valid",
            "robot_stance_reachable",
            "task_reachability",
        ],
        soft_priors=priors,
        reference_ids=[item.reference_id for item in references],
    )


def write_layered_scene_plan(path: Path, plan: LayeredScenePlan) -> None:
    if path.exists():
        raise FileExistsError(f"refusing to overwrite layered scene plan: {path}")
    atomic_write_text(
        path,
        json.dumps(plan.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
    )
