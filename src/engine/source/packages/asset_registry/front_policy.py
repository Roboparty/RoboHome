from __future__ import annotations

from packages.asset_registry.certification_models import (
    CardinalAxis,
    FrontConfidenceGrade,
    FrontReviewStatus,
)
from packages.asset_registry.descriptors import AssetDescriptor

_GRADE_RANK = {
    FrontConfidenceGrade.AMBIGUOUS: 0,
    FrontConfidenceGrade.UNKNOWN: 0,
    FrontConfidenceGrade.LOW: 1,
    FrontConfidenceGrade.MEDIUM: 2,
    FrontConfidenceGrade.HIGH: 3,
    FrontConfidenceGrade.VERIFIED: 4,
}
_CARDINAL = {"+X", "-X", "+Y", "-Y"}


def front_meets_requirement(
    descriptor: AssetDescriptor,
    *,
    minimum: FrontConfidenceGrade = FrontConfidenceGrade.HIGH,
) -> bool:
    """Return whether a descriptor has a hash-bound, usable functional front."""

    structured = (
        descriptor.functional_front_axis in _CARDINAL
        and _GRADE_RANK[descriptor.front_confidence_grade] >= _GRADE_RANK[minimum]
        and bool(descriptor.front_evidence)
        and descriptor.review_status
        in {FrontReviewStatus.AUTO_REVIEWED, FrontReviewStatus.HUMAN_VERIFIED}
    )
    if structured:
        return True
    # Compatibility bridge for immutable v2.0 indexes.  It is deliberately
    # equivalent to VERIFIED only; weaker legacy metadata cannot pass a
    # direction-sensitive placement gate.
    return (
        minimum != FrontConfidenceGrade.VERIFIED
        or descriptor.front_axis_source in {"multiview_verified", "manual_override"}
    ) and (
        descriptor.front_axis_source in {"multiview_verified", "manual_override"}
        and descriptor.confidence.get("front_axis", 0.0) >= 0.9
        and bool(descriptor.front_axis_evidence)
    )


def effective_functional_front_axis(
    descriptor: AssetDescriptor,
    *,
    minimum: FrontConfidenceGrade = FrontConfidenceGrade.HIGH,
) -> CardinalAxis | None:
    if not front_meets_requirement(descriptor, minimum=minimum):
        return None
    if descriptor.functional_front_axis in _CARDINAL:
        return descriptor.functional_front_axis  # type: ignore[return-value]
    return descriptor.front_axis


def front_grade_rank(value: FrontConfidenceGrade) -> int:
    return _GRADE_RANK[value]
