from __future__ import annotations

import hashlib
import json
import math
import random
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, cast

from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.asset_registry.certification_models import (
    CardinalAxis,
    FrontAxis,
    FrontConfidenceGrade,
    FrontEvidence,
    FrontMethod,
    FrontReviewStatus,
    SymmetryType,
)
from packages.asset_registry.descriptors import AssetDescriptor
from packages.core.files import atomic_write_text

AXES: tuple[CardinalAxis, ...] = ("+X", "-X", "+Y", "-Y")
OPPOSITE: dict[CardinalAxis, CardinalAxis] = {
    "+X": "-X",
    "-X": "+X",
    "+Y": "-Y",
    "-Y": "+Y",
}
YAW_TO_CANONICAL_FRONT: dict[CardinalAxis, float] = {
    "+Y": 0.0,
    "+X": 90.0,
    "-Y": 180.0,
    "-X": -90.0,
}
EVIDENCE_WEIGHTS = {
    "human_review": 1.50,
    "multiview": 1.25,
    "articulation": 1.20,
    "handle": 1.20,
    "affordance": 1.10,
    "vlm_vote": 1.00,
    "embedding_vote": 0.90,
    "geometry": 0.85,
    "wall_clearance": 0.80,
    "source_metadata": 0.70,
    "dataset_convention": 0.60,
    "symmetry": 1.25,
}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class CategoryFrontDefinition(_StrictModel):
    version: Literal["front-definitions-v1"] = "front-definitions-v1"
    definition_id: str
    categories: set[str]
    functional_semantics: Literal[
        "seating_gaze",
        "bed_foot",
        "operation_side",
        "screen_normal",
        "none",
        "unknown",
    ]
    visual_matches_functional: bool = True
    back_is_opposite_functional: bool = False
    default_symmetry: SymmetryType = SymmetryType.UNKNOWN
    explanation: str


FRONT_DEFINITIONS: tuple[CategoryFrontDefinition, ...] = (
    CategoryFrontDefinition(
        definition_id="seating-v1",
        categories={"sofa", "chair", "armchair", "office chair", "dining chair"},
        functional_semantics="seating_gaze",
        back_is_opposite_functional=True,
        explanation=(
            "functional_front is the direction a seated person faces; "
            "back_axis is the backrest side"
        ),
    ),
    CategoryFrontDefinition(
        definition_id="bed-v1",
        categories={"bed", "single bed", "double bed", "bunk bed"},
        functional_semantics="bed_foot",
        back_is_opposite_functional=True,
        explanation=(
            "head_axis is the headboard side and foot_axis is the opposite bed-foot direction"
        ),
    ),
    CategoryFrontDefinition(
        definition_id="articulated-storage-v1",
        categories={
            "cabinet",
            "wardrobe",
            "refrigerator",
            "fridge",
            "drawer",
            "chest of drawers",
            "bookcase",
        },
        functional_semantics="operation_side",
        back_is_opposite_functional=True,
        explanation="functional_front is the door, drawer, or handle operation side",
    ),
    CategoryFrontDefinition(
        definition_id="display-v1",
        categories={"television", "tv", "display", "monitor", "computer monitor"},
        functional_semantics="screen_normal",
        back_is_opposite_functional=True,
        explanation="functional_front is the outward screen normal",
    ),
    CategoryFrontDefinition(
        definition_id="symmetric-none-v1",
        categories={
            "round table",
            "table",
            "round stool",
            "stool",
            "round trash can",
            "trash can",
            "plant",
            "vase",
        },
        functional_semantics="none",
        visual_matches_functional=False,
        default_symmetry=SymmetryType.ROTATIONAL,
        explanation=(
            "category permits NONE; direction must not be invented without asymmetric evidence"
        ),
    ),
)


class FrontCertificationResult(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    asset_id: str
    asset_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    category: str
    category_definition_id: str
    category_front_definition_version: Literal["front-definitions-v1"] = "front-definitions-v1"
    visual_front_axis: FrontAxis
    functional_front_axis: FrontAxis
    back_axis: FrontAxis
    head_axis: FrontAxis = "AMBIGUOUS"
    foot_axis: FrontAxis = "AMBIGUOUS"
    symmetry_type: SymmetryType
    front_yaw_deg: float
    front_method: FrontMethod
    front_confidence: float = Field(ge=0.0, le=1.0)
    confidence_grade: FrontConfidenceGrade
    review_status: FrontReviewStatus
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    evidence: list[FrontEvidence]
    conflicts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_result(self) -> FrontCertificationResult:
        if not math.isfinite(self.front_yaw_deg):
            raise ValueError("front_yaw_deg must be finite")
        if self.confidence_grade == FrontConfidenceGrade.VERIFIED:
            if self.front_confidence < 0.9:
                raise ValueError("VERIFIED result requires confidence >= 0.9")
            kinds = {item.kind for item in self.evidence}
            if not kinds & {"human_review", "multiview"}:
                raise ValueError("VERIFIED result requires human or multiview evidence")
        if self.review_status == FrontReviewStatus.NEEDS_REVIEW and not self.conflicts:
            raise ValueError("review queue items require a conflict reason")
        if self.review_status == FrontReviewStatus.HUMAN_VERIFIED and (
            not self.reviewed_by or self.reviewed_at is None
        ):
            raise ValueError("human-verified result requires reviewer provenance")
        return self


def definition_for_category(category: str) -> CategoryFrontDefinition:
    normalized = category.casefold().strip().replace("_", " ")
    exact = [item for item in FRONT_DEFINITIONS if normalized in item.categories]
    if exact:
        return exact[0]
    for item in FRONT_DEFINITIONS:
        if any(token in normalized for token in item.categories if len(token) >= 4):
            return item
    return CategoryFrontDefinition(
        definition_id="unknown-v1",
        categories={normalized or "unknown"},
        functional_semantics="unknown",
        visual_matches_functional=False,
        explanation="no category-specific front definition is registered",
    )


@dataclass(frozen=True)
class _Vote:
    axis: FrontAxis
    confidence: float
    margin: float
    kinds: frozenset[str]
    conflicts: tuple[str, ...]


def _vote(evidence: Sequence[FrontEvidence], target: str) -> _Vote:
    selected = [item for item in evidence if item.target == target]
    if not selected:
        return _Vote("AMBIGUOUS", 0.0, 0.0, frozenset(), ())
    special: defaultdict[str, float] = defaultdict(float)
    scores: defaultdict[str, float] = defaultdict(float)
    support: defaultdict[str, float] = defaultdict(float)
    axes_seen: dict[str, set[str]] = defaultdict(set)
    for item in selected:
        weight = EVIDENCE_WEIGHTS[item.kind]
        weighted = item.confidence * weight
        if item.axis in {"NONE", "AMBIGUOUS"}:
            special[item.axis] += weighted
        else:
            scores[item.axis] += weighted
            support[item.axis] += weight
            if item.confidence >= 0.75:
                axes_seen[item.axis].add(item.kind)
    conflicts: list[str] = []
    candidates = {**scores, **special}
    if not candidates:
        return _Vote("AMBIGUOUS", 0.0, 0.0, frozenset(), tuple(conflicts))
    ordered = sorted(candidates, key=lambda axis: (-candidates[axis], axis))
    best = ordered[0]
    runner_up = candidates[ordered[1]] if len(ordered) > 1 else 0.0
    strong_axes = sorted(axis for axis, kinds in axes_seen.items() if kinds)
    high_trust_kinds = {"human_review", "multiview", "articulation", "handle"}
    high_trust_axes = sorted(axis for axis, kinds in axes_seen.items() if kinds & high_trust_kinds)
    disagreement_ratio = runner_up / max(candidates[best], 1.0e-9)
    if len(high_trust_axes) > 1 or (len(strong_axes) > 1 and disagreement_ratio >= 0.65):
        conflicts.append(f"high_confidence_axis_disagreement:{','.join(strong_axes)}")
    total = sum(candidates.values())
    confidence = candidates[best] / total if total else 0.0
    margin = (candidates[best] - runner_up) / max(candidates[best], 1.0e-9)
    if best not in {"NONE", "AMBIGUOUS"}:
        agreement = scores[best] / max(support[best], 1.0e-9)
        confidence = min(0.99, 0.55 * confidence + 0.45 * agreement)
    if margin < 0.15 and len(ordered) > 1:
        conflicts.append(f"low_vote_margin:{margin:.3f}")
    if conflicts:
        best = "AMBIGUOUS"
        confidence = min(confidence, 0.49)
    return _Vote(
        cast(FrontAxis, best),
        round(confidence, 6),
        round(margin, 6),
        frozenset(item.kind for item in selected),
        tuple(conflicts),
    )


def _descriptor_evidence(descriptor: AssetDescriptor) -> list[FrontEvidence]:
    kind_map = {
        "source_metadata": "source_metadata",
        "dataset_convention": "dataset_convention",
        "geometry_heuristic": "geometry",
        "multiview_verified": "multiview",
        "manual_override": "source_metadata",
        "unknown": "dataset_convention",
    }
    confidence = float(descriptor.confidence.get("front_axis", 0.0))
    if confidence <= 0.0:
        confidence = 0.35 if descriptor.front_axis_source == "unknown" else 0.55
    kind = kind_map[descriptor.front_axis_source]
    reviewer: dict[str, Any] = {}
    if (
        descriptor.front_axis_source == "manual_override"
        and descriptor.reviewed_by
        and descriptor.reviewed_at is not None
    ):
        kind = "human_review"
        reviewer = {
            "reviewed_by": descriptor.reviewed_by,
            "reviewed_at": descriptor.reviewed_at,
        }
    evidence = [
        FrontEvidence(
            evidence_id=f"descriptor:{descriptor.asset_id}:legacy-front",
            kind=kind,  # type: ignore[arg-type]
            target="functional_front",
            axis=descriptor.front_axis,
            confidence=confidence,
            source_hash=descriptor.sha256,
            note=(
                "compatibility evidence from AssetDescriptor/2.0 front_axis; "
                "legacy human provenance is incomplete"
                if descriptor.front_axis_source == "manual_override" and not reviewer
                else "compatibility evidence from AssetDescriptor/2.0 front_axis"
            ),
            **reviewer,
        )
    ]
    if descriptor.front_axis_source in {"multiview_verified", "manual_override"}:
        evidence.append(
            evidence[0].model_copy(
                update={
                    "evidence_id": f"descriptor:{descriptor.asset_id}:legacy-visual-front",
                    "target": "visual_front",
                }
            )
        )
    return evidence


def _grade(
    vote: _Vote, evidence: Sequence[FrontEvidence]
) -> tuple[FrontConfidenceGrade, FrontReviewStatus, FrontMethod]:
    if vote.conflicts or vote.axis == "AMBIGUOUS":
        return (
            FrontConfidenceGrade.AMBIGUOUS,
            FrontReviewStatus.NEEDS_REVIEW,
            FrontMethod.UNKNOWN,
        )
    kinds = {item.kind for item in evidence}
    human = "human_review" in kinds
    multiview = "multiview" in kinds
    if vote.confidence >= 0.9 and (human or multiview):
        method = FrontMethod.HUMAN_REVIEW if human else FrontMethod.MULTIVIEW_CONSENSUS
        review = FrontReviewStatus.HUMAN_VERIFIED if human else FrontReviewStatus.AUTO_REVIEWED
        return FrontConfidenceGrade.VERIFIED, review, method
    if vote.confidence >= 0.8 and len(kinds) >= 2:
        method = (
            FrontMethod.AFFORDANCE_CONSENSUS
            if kinds & {"articulation", "handle", "affordance"}
            else FrontMethod.DATASET_AND_GEOMETRY
        )
        return FrontConfidenceGrade.HIGH, FrontReviewStatus.AUTO_REVIEWED, method
    if vote.confidence >= 0.6 and len(kinds) >= 2:
        return (
            FrontConfidenceGrade.MEDIUM,
            FrontReviewStatus.AUTO_REVIEWED,
            FrontMethod.DATASET_AND_GEOMETRY,
        )
    if vote.confidence > 0.0:
        method = (
            FrontMethod.GEOMETRY_HEURISTIC
            if "geometry" in kinds
            else FrontMethod.DATASET_CONVENTION
        )
        return FrontConfidenceGrade.LOW, FrontReviewStatus.NEEDS_REVIEW, method
    return FrontConfidenceGrade.UNKNOWN, FrontReviewStatus.NEEDS_REVIEW, FrontMethod.UNKNOWN


def certify_front(
    descriptor: AssetDescriptor,
    evidence: Sequence[FrontEvidence] = (),
    *,
    unresolved_policy: Literal["queue", "reject"] = "queue",
) -> FrontCertificationResult:
    definition = definition_for_category(descriptor.category)
    combined = [*_descriptor_evidence(descriptor), *evidence]
    functional = _vote(combined, "functional_front")
    visual = _vote(combined, "visual_front")
    back = _vote(combined, "back_axis")
    symmetry_evidence = [item for item in combined if item.target == "symmetry"]
    symmetry = definition.default_symmetry
    if any(item.axis == "NONE" and item.confidence >= 0.7 for item in symmetry_evidence):
        symmetry = SymmetryType.ROTATIONAL

    conflicts = [*functional.conflicts, *visual.conflicts, *back.conflicts]
    if definition.functional_semantics == "none" and not [
        item
        for item in combined
        if item.target == "functional_front" and item.kind != "dataset_convention"
    ]:
        functional = _Vote("NONE", 0.95, 1.0, frozenset({"symmetry"}), ())
        visual = _Vote("NONE", 0.85, 1.0, frozenset({"symmetry"}), ())
        combined.append(
            FrontEvidence(
                evidence_id=f"category:{definition.definition_id}",
                kind="symmetry",
                target="symmetry",
                axis="NONE",
                confidence=0.95,
                note=definition.explanation,
            )
        )
    elif visual.axis == "AMBIGUOUS" and definition.visual_matches_functional:
        visual = functional

    functional_axis = functional.axis
    back_axis = back.axis
    if (
        back_axis == "AMBIGUOUS"
        and definition.back_is_opposite_functional
        and functional_axis in AXES
    ):
        back_axis = OPPOSITE[functional_axis]
    head_axis: FrontAxis = "AMBIGUOUS"
    foot_axis: FrontAxis = "AMBIGUOUS"
    if definition.functional_semantics == "bed_foot" and functional_axis in AXES:
        foot_axis = functional_axis
        head_axis = OPPOSITE[functional_axis]
        back_axis = head_axis

    selected_evidence = [
        item for item in combined if item.target in {"functional_front", "visual_front"}
    ]
    grade, review, method = _grade(functional, selected_evidence)
    if functional_axis == "NONE":
        grade = FrontConfidenceGrade.HIGH
        review = FrontReviewStatus.AUTO_REVIEWED
        method = FrontMethod.SYMMETRY
    if review == FrontReviewStatus.NEEDS_REVIEW and not conflicts:
        conflicts.append("insufficient_independent_evidence")
    if unresolved_policy == "reject" and review == FrontReviewStatus.NEEDS_REVIEW:
        review = FrontReviewStatus.REJECTED
    yaw = YAW_TO_CANONICAL_FRONT.get(functional_axis, 0.0)  # type: ignore[arg-type]
    human_evidence = [
        item
        for item in combined
        if item.kind == "human_review" and item.reviewed_by and item.reviewed_at is not None
    ]
    human_evidence.sort(key=lambda item: (item.reviewed_at or datetime.min).isoformat())
    latest_human = human_evidence[-1] if human_evidence else None
    return FrontCertificationResult(
        asset_id=descriptor.asset_id,
        asset_sha256=descriptor.sha256,
        category=descriptor.category,
        category_definition_id=definition.definition_id,
        visual_front_axis=visual.axis,
        functional_front_axis=functional_axis,
        back_axis=back_axis,
        head_axis=head_axis,
        foot_axis=foot_axis,
        symmetry_type=symmetry,
        front_yaw_deg=yaw,
        front_method=method,
        front_confidence=functional.confidence,
        confidence_grade=grade,
        review_status=review,
        reviewed_by=latest_human.reviewed_by if latest_human else None,
        reviewed_at=latest_human.reviewed_at if latest_human else None,
        evidence=combined,
        conflicts=sorted(set(conflicts)),
    )


def apply_front_result(
    descriptor: AssetDescriptor, result: FrontCertificationResult
) -> AssetDescriptor:
    if descriptor.asset_id != result.asset_id or descriptor.sha256 != result.asset_sha256:
        raise ValueError("front result is not bound to this descriptor identity")
    confidence = dict(descriptor.confidence)
    confidence["front_axis"] = result.front_confidence
    legacy_source = {
        FrontMethod.HUMAN_REVIEW: "manual_override",
        FrontMethod.MULTIVIEW_CONSENSUS: "multiview_verified",
        FrontMethod.DATASET_CONVENTION: "dataset_convention",
        FrontMethod.GEOMETRY_HEURISTIC: "geometry_heuristic",
    }.get(result.front_method, "unknown")
    observed = list(descriptor.observed_fields)
    inferred = list(descriptor.inferred_fields)
    front_axis = descriptor.front_axis
    front_axis_evidence = list(descriptor.front_axis_evidence)
    if result.functional_front_axis in AXES:
        front_axis = result.functional_front_axis
        front_axis_evidence.extend(item.source_uri or item.evidence_id for item in result.evidence)
        if legacy_source in {"multiview_verified", "manual_override"}:
            observed = sorted(set(observed) | {"front_axis"})
            inferred = [item for item in inferred if item != "front_axis"]
        elif "front_axis" not in observed:
            inferred = sorted(set(inferred) | {"front_axis"})
    payload = descriptor.model_dump(mode="python")
    payload.update(
        {
            "schema_version": "2.1",
            "front_axis": front_axis,
            "front_axis_source": legacy_source,
            "front_axis_evidence": sorted(set(front_axis_evidence)),
            "visual_front_axis": result.visual_front_axis,
            "functional_front_axis": result.functional_front_axis,
            "back_axis": result.back_axis,
            "head_axis": result.head_axis,
            "foot_axis": result.foot_axis,
            "front_yaw_deg": result.front_yaw_deg,
            "front_method": result.front_method,
            "front_confidence": result.front_confidence,
            "front_confidence_grade": result.confidence_grade,
            "front_evidence": result.evidence,
            "symmetry_type": result.symmetry_type,
            "category_front_definition_version": result.category_front_definition_version,
            "review_status": result.review_status,
            "reviewed_by": result.reviewed_by,
            "reviewed_at": result.reviewed_at,
            "observed_fields": observed,
            "inferred_fields": inferred,
            "confidence": confidence,
        }
    )
    return AssetDescriptor.model_validate(payload)


def load_descriptor_index(path: Path, *, active_only: bool = True) -> list[AssetDescriptor]:
    uri = f"file:{path.resolve()}?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    try:
        where = " WHERE status='ACTIVE'" if active_only else ""
        rows = connection.execute(
            f"SELECT descriptor_json FROM asset_descriptors{where} ORDER BY asset_id"
        ).fetchall()
    finally:
        connection.close()
    return [AssetDescriptor.model_validate_json(row[0]) for row in rows]


def load_evidence_jsonl(path: Path | None) -> dict[str, list[FrontEvidence]]:
    output: dict[str, list[FrontEvidence]] = defaultdict(list)
    if path is None:
        return output
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        payload = json.loads(line)
        asset_id = payload.pop("asset_id", None)
        if not isinstance(asset_id, str):
            raise ValueError(f"front evidence line {line_number} requires asset_id")
        output[asset_id].append(FrontEvidence.model_validate(payload))
    return output


def _label_font() -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    return ImageFont.load_default()


def build_contact_sheet(
    descriptors: Sequence[AssetDescriptor],
    results: dict[str, FrontCertificationResult],
    output: Path,
    *,
    sample_size: int = 24,
    seed: int = 0,
) -> int:
    candidates = [
        descriptor
        for descriptor in descriptors
        if descriptor.asset_id in results
        and any(Path(path).is_file() for path in descriptor.multiview_images)
    ]
    random.Random(seed).shuffle(candidates)
    selected = candidates[:sample_size]
    if not selected:
        return 0
    thumb_w, thumb_h, label_h = 180, 150, 54
    views_per_asset = 4
    sheet = Image.new(
        "RGB", (views_per_asset * thumb_w, len(selected) * (thumb_h + label_h)), "white"
    )
    draw = ImageDraw.Draw(sheet)
    font = _label_font()
    for row, descriptor in enumerate(selected):
        result = results[descriptor.asset_id]
        y = row * (thumb_h + label_h)
        paths = [Path(path) for path in descriptor.multiview_images if Path(path).is_file()][:4]
        for column in range(views_per_asset):
            x = column * thumb_w
            if column < len(paths):
                with Image.open(paths[column]) as source:
                    image = source.convert("RGB")
                    image.thumbnail((thumb_w - 4, thumb_h - 4))
                    paste_x = x + (thumb_w - image.width) // 2
                    paste_y = y + (thumb_h - image.height) // 2
                    sheet.paste(image, (paste_x, paste_y))
            draw.rectangle((x, y, x + thumb_w - 1, y + thumb_h - 1), outline="#666666")
        label = (
            f"{descriptor.asset_id[:64]}\n{descriptor.category}  "
            f"functional={result.functional_front_axis} "
            f"visual={result.visual_front_axis}  {result.confidence_grade.value} "
            f"{result.front_confidence:.2f}"
        )
        draw.multiline_text((4, y + thumb_h + 3), label, fill="black", font=font, spacing=2)
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output)
    return len(selected)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def batch_certify_fronts(
    *,
    source_index: Path,
    output_dir: Path,
    evidence_path: Path | None = None,
    categories: set[str] | None = None,
    limit: int | None = None,
    contact_sheet_sample_size: int = 24,
    seed: int = 0,
    autonomous: bool = False,
) -> dict[str, Any]:
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite front certification output: {output_dir}")
    descriptors = load_descriptor_index(source_index)
    if categories:
        normalized = {item.casefold() for item in categories}
        descriptors = [item for item in descriptors if item.category.casefold() in normalized]
    if limit is not None:
        descriptors = descriptors[:limit]
    evidence = load_evidence_jsonl(evidence_path)
    results = {
        descriptor.asset_id: certify_front(
            descriptor,
            evidence.get(descriptor.asset_id, ()),
            unresolved_policy="reject" if autonomous else "queue",
        )
        for descriptor in descriptors
    }
    migrated = [apply_front_result(item, results[item.asset_id]) for item in descriptors]
    output_dir.mkdir(parents=True, exist_ok=False)
    descriptor_jsonl = output_dir / "asset_descriptors.front-certified.jsonl"
    result_jsonl = output_dir / "front_certifications.jsonl"
    unresolved_jsonl = output_dir / (
        "front_auto_rejections.jsonl" if autonomous else "front_review_queue.jsonl"
    )
    atomic_write_text(
        descriptor_jsonl,
        "".join(item.model_dump_json() + "\n" for item in migrated),
    )
    atomic_write_text(
        result_jsonl,
        "".join(results[key].model_dump_json() + "\n" for key in sorted(results)),
    )
    atomic_write_text(
        unresolved_jsonl,
        "".join(
            results[key].model_dump_json() + "\n"
            for key in sorted(results)
            if results[key].review_status
            == (FrontReviewStatus.REJECTED if autonomous else FrontReviewStatus.NEEDS_REVIEW)
        ),
    )
    contact_sheet = output_dir / "front_contact_sheet.png"
    contact_count = build_contact_sheet(
        descriptors,
        results,
        contact_sheet,
        sample_size=contact_sheet_sample_size,
        seed=seed,
    )
    if not contact_count:
        contact_sheet = None  # type: ignore[assignment]
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "source_index": str(source_index.resolve()),
        "source_index_sha256": _sha256(source_index),
        "source_index_preserved": True,
        "adjudication_mode": "autonomous_reject_unresolved" if autonomous else "review_queue",
        "processed": len(results),
        "confidence_grades": dict(
            sorted(Counter(item.confidence_grade.value for item in results.values()).items())
        ),
        "review_statuses": dict(
            sorted(Counter(item.review_status.value for item in results.values()).items())
        ),
        "review_queue_count": sum(
            item.review_status == FrontReviewStatus.NEEDS_REVIEW for item in results.values()
        ),
        "auto_rejection_count": sum(
            item.review_status == FrontReviewStatus.REJECTED for item in results.values()
        ),
        "contact_sheet_assets": contact_count,
        "files": {},
    }
    for path in (descriptor_jsonl, result_jsonl, unresolved_jsonl, contact_sheet):
        if path is not None and path.is_file():
            report["files"][path.name] = {"path": str(path), "sha256": _sha256(path)}
    atomic_write_text(
        output_dir / "front_certification_report.json",
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return report
