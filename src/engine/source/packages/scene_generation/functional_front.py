from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, cast

import numpy as np
import trimesh
from pydantic import BaseModel, ConfigDict, Field

from packages.asset_registry.descriptors import AssetDescriptor
from packages.asset_registry.front_certification import definition_for_category
from packages.asset_registry.front_policy import effective_functional_front_axis

FunctionalSemantics = Literal[
    "seating_gaze", "bed_foot", "operation_side", "screen_normal"
]
GeometryFunctionalSemantics = Literal["seating_gaze", "bed_foot"]
FunctionalAxis = Literal["+X", "-X", "+Y", "-Y"]

_AXIS_VECTORS: dict[FunctionalAxis, np.ndarray] = {
    "+X": np.asarray((1.0, 0.0)),
    "-X": np.asarray((-1.0, 0.0)),
    "+Y": np.asarray((0.0, 1.0)),
    "-Y": np.asarray((0.0, -1.0)),
}
_OPPOSITE: dict[FunctionalAxis, FunctionalAxis] = {
    "+X": "-X",
    "-X": "+X",
    "+Y": "-Y",
    "-Y": "+Y",
}
_CERTIFIED_DESCRIPTOR_SOURCES = {"multiview_verified", "manual_override"}


class FunctionalFrontCertificate(BaseModel):
    """Hash-bound evidence for the side a person or robot functionally faces.

    Authored forward vectors are not sufficient for asymmetric furniture.  A
    Geometry certificates treat a seating backrest or bed headboard as the
    back. Storage/display certificates instead consume the descriptor's
    autonomous, hash-bound multiview affordance result.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    asset_id: str
    asset_sha256: str
    semantics: FunctionalSemantics
    functional_front_axis: FunctionalAxis
    detected_back_axis: FunctionalAxis
    source: Literal[
        "geometry_backrest_verified",
        "geometry_headboard_verified",
        "multiview_geometry_consensus",
        "multiview_affordance_consensus",
    ]
    confidence: float = Field(ge=0.0, le=1.0)
    score_by_axis: dict[str, float]
    score_margin: float = Field(ge=0.0)
    opposite_side_margin: float
    evidence: list[str]


def opposite_axis(axis: FunctionalAxis) -> FunctionalAxis:
    return _OPPOSITE[axis]


def _canonical_vertices(descriptor: AssetDescriptor) -> np.ndarray:
    source = Path(descriptor.canonical_path)
    loaded = trimesh.load(str(source), force="scene", process=False)
    meshes: list[Any] = (
        list(loaded.geometry.values()) if isinstance(loaded, trimesh.Scene) else [loaded]
    )
    transform = np.asarray(descriptor.canonical_transform, dtype=np.float64).reshape(4, 4)
    transformed: list[np.ndarray] = []
    for mesh in meshes:
        vertices = np.asarray(mesh.vertices, dtype=np.float64)
        if not len(vertices):
            continue
        homogeneous = np.column_stack((vertices, np.ones(len(vertices))))
        transformed.append((homogeneous @ transform.T)[:, :3])
    if not transformed:
        raise ValueError(f"functional-front mesh is empty: {descriptor.asset_id}")
    return np.concatenate(transformed, axis=0)


def _back_support_scores(vertices: np.ndarray) -> dict[FunctionalAxis, float]:
    low = vertices.min(axis=0)
    high = vertices.max(axis=0)
    span = np.maximum(high - low, 1.0e-9)
    normalized_z = (vertices[:, 2] - low[2]) / span[2]
    output: dict[FunctionalAxis, float] = {}
    for axis, direction in _AXIS_VECTORS.items():
        projection = vertices[:, :2] @ direction
        threshold = projection.max() - 0.22 * (projection.max() - projection.min())
        edge_z = normalized_z[projection >= threshold]
        if len(edge_z) < 12:
            output[axis] = 0.0
            continue
        high_fraction = float(np.mean(edge_z >= 0.58))
        upper = edge_z[edge_z >= 0.42]
        upper_mean = float(np.mean(upper)) if len(upper) else 0.0
        p90 = float(np.quantile(edge_z, 0.90))
        output[axis] = 0.55 * high_fraction + 0.30 * upper_mean + 0.15 * p90
    return output


def certificate_from_vertices(
    *,
    descriptor: AssetDescriptor,
    semantics: GeometryFunctionalSemantics,
    vertices: np.ndarray,
) -> FunctionalFrontCertificate:
    scores = _back_support_scores(vertices)
    ordered = sorted(scores, key=lambda axis: (-scores[axis], axis))
    back = ordered[0]
    functional = opposite_axis(back)
    score_margin = scores[back] - scores[ordered[1]]
    opposite_margin = scores[back] - scores[functional]
    if score_margin < 0.10 or opposite_margin < 0.18:
        raise ValueError(
            "functional front is geometrically ambiguous: "
            f"asset={descriptor.asset_id} semantics={semantics} "
            f"scores={{{', '.join(f'{axis}:{scores[axis]:.3f}' for axis in ordered)}}}"
        )
    descriptor_is_certified = (
        descriptor.front_axis_source in _CERTIFIED_DESCRIPTOR_SOURCES
        and descriptor.confidence.get("front_axis", 0.0) >= 0.9
    )
    if descriptor_is_certified and descriptor.front_axis != functional:
        raise ValueError(
            "multiview and geometry functional fronts disagree: "
            f"asset={descriptor.asset_id} multiview={descriptor.front_axis} "
            f"geometry={functional}"
        )
    confidence = min(
        0.99,
        0.82 + 0.45 * score_margin + 0.18 * max(0.0, opposite_margin - 0.18),
    )
    if descriptor_is_certified:
        source = "multiview_geometry_consensus"
        confidence = max(confidence, float(descriptor.confidence["front_axis"]))
    elif semantics == "bed_foot":
        source = "geometry_headboard_verified"
    else:
        source = "geometry_backrest_verified"
    noun = "headboard" if semantics == "bed_foot" else "backrest"
    return FunctionalFrontCertificate(
        asset_id=descriptor.asset_id,
        asset_sha256=descriptor.sha256,
        semantics=semantics,
        functional_front_axis=functional,
        detected_back_axis=back,
        source=source,  # type: ignore[arg-type]
        confidence=round(confidence, 6),
        score_by_axis={axis: round(score, 6) for axis, score in scores.items()},
        score_margin=round(score_margin, 6),
        opposite_side_margin=round(opposite_margin, 6),
        evidence=[
            f"canonical mesh {noun} side={back}",
            f"functional direction is opposite {noun}: {functional}",
            f"dominance margin={score_margin:.6f}",
            f"opposite-side margin={opposite_margin:.6f}",
            "certificate is bound to the immutable asset SHA-256",
        ],
    )


@lru_cache(maxsize=512)
def _cached_certificate(
    descriptor_json: str,
    semantics: GeometryFunctionalSemantics,
) -> FunctionalFrontCertificate:
    descriptor = AssetDescriptor.model_validate_json(descriptor_json)
    return certificate_from_vertices(
        descriptor=descriptor,
        semantics=semantics,
        vertices=_canonical_vertices(descriptor),
    )


def certify_functional_front(
    descriptor: AssetDescriptor,
    semantics: FunctionalSemantics,
) -> FunctionalFrontCertificate:
    if semantics in {"operation_side", "screen_normal"}:
        axis = effective_functional_front_axis(descriptor)
        if axis is None:
            raise ValueError(
                "direction-sensitive asset lacks an autonomous HIGH/VERIFIED front: "
                f"asset={descriptor.asset_id} semantics={semantics} "
                f"grade={descriptor.front_confidence_grade.value} "
                f"review={descriptor.review_status.value}"
            )
        evidence = [
            (
                f"{item.kind}:{item.target}:{item.axis}:"
                f"{item.source_hash or descriptor.sha256}"
            )
            for item in descriptor.front_evidence
            if item.target in {"functional_front", "visual_front"}
        ]
        if not evidence:
            raise ValueError("descriptor front certificate has no structured evidence")
        certificate = FunctionalFrontCertificate(
            asset_id=descriptor.asset_id,
            asset_sha256=descriptor.sha256,
            semantics=semantics,
            functional_front_axis=axis,
            detected_back_axis=opposite_axis(axis),
            source="multiview_affordance_consensus",
            confidence=descriptor.front_confidence,
            score_by_axis={axis: descriptor.front_confidence},
            score_margin=descriptor.front_confidence,
            opposite_side_margin=descriptor.front_confidence,
            evidence=[
                *evidence,
                "certificate is bound to the immutable asset SHA-256",
            ],
        )
    else:
        certificate = _cached_certificate(descriptor.model_dump_json(), semantics)
    source = Path(descriptor.canonical_path)
    if not source.is_file():
        raise FileNotFoundError(source)
    # AssetDescriptor identity is checked again in the compilation stage.  This
    # check prevents a caller from applying a cached certificate to another ID.
    if certificate.asset_id != descriptor.asset_id or certificate.asset_sha256 != descriptor.sha256:
        raise ValueError("functional-front certificate identity mismatch")
    if not math.isfinite(certificate.confidence) or certificate.confidence < 0.85:
        raise ValueError("functional-front certificate confidence below 0.85")
    return certificate


def functional_front_cache_stats() -> dict[str, int]:
    info = _cached_certificate.cache_info()
    return {
        "hits": info.hits,
        "misses": info.misses,
        "maxsize": int(info.maxsize or 0),
        "currsize": info.currsize,
    }


def semantics_for_category(category: str) -> FunctionalSemantics | None:
    semantics = definition_for_category(category).functional_semantics
    if semantics in {"seating_gaze", "bed_foot", "operation_side", "screen_normal"}:
        return cast(FunctionalSemantics, semantics)
    return None


def certificate_payload(certificate: FunctionalFrontCertificate) -> dict[str, Any]:
    return certificate.model_dump(mode="json")
