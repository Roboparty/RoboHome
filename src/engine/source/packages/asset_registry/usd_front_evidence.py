from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from packages.asset_registry.certification_models import CardinalAxis, FrontEvidence

OPPOSITE: dict[CardinalAxis, CardinalAxis] = {
    "+X": "-X",
    "-X": "+X",
    "+Y": "-Y",
    "-Y": "+Y",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def infer_exposed_axis(
    bounds_min: tuple[float, float, float],
    bounds_max: tuple[float, float, float],
    points: list[tuple[float, float, float]],
) -> tuple[CardinalAxis, float]:
    """Infer which horizontal bounding-box side contains exposed affordance points."""

    if not points:
        raise ValueError("at least one affordance point is required")
    extents = [bounds_max[index] - bounds_min[index] for index in range(3)]
    if extents[0] <= 0 or extents[1] <= 0:
        raise ValueError("asset bounds must have positive horizontal extents")
    votes: dict[CardinalAxis, float] = {axis: 0.0 for axis in OPPOSITE}
    for point in points:
        normalized_distances: dict[CardinalAxis, float] = {
            "-X": abs(point[0] - bounds_min[0]) / extents[0],
            "+X": abs(bounds_max[0] - point[0]) / extents[0],
            "-Y": abs(point[1] - bounds_min[1]) / extents[1],
            "+Y": abs(bounds_max[1] - point[1]) / extents[1],
        }
        best = min(normalized_distances, key=normalized_distances.__getitem__)
        votes[best] += max(0.0, 1.0 - normalized_distances[best])
    ordered = sorted(votes, key=lambda axis: (-votes[axis], axis))
    total = sum(votes.values())
    confidence = votes[ordered[0]] / total if total else 0.0
    if confidence < 0.65:
        raise ValueError(f"affordance points do not identify one exposed side: {votes}")
    return ordered[0], round(min(0.99, 0.75 + 0.25 * confidence), 6)


def inspect_usd_operation_front(
    *,
    asset_id: str,
    asset_path: Path,
) -> tuple[list[FrontEvidence], dict[str, Any]]:
    """Extract hash-bound handle and joint evidence from a native USD articulation."""

    from pxr import Usd, UsdGeom, UsdPhysics  # type: ignore[import-not-found]

    asset_path = asset_path.resolve()
    if not asset_path.is_file():
        raise FileNotFoundError(asset_path)
    asset_sha256 = _sha256(asset_path)
    stage = Usd.Stage.Open(str(asset_path))
    if stage is None:
        raise ValueError(f"USD stage could not be opened: {asset_path}")
    cache = UsdGeom.BBoxCache(
        Usd.TimeCode.Default(),
        [UsdGeom.Tokens.default_, UsdGeom.Tokens.render, UsdGeom.Tokens.proxy],
    )
    root = stage.GetDefaultPrim()
    if not root:
        raise ValueError("USD stage has no default prim")
    bounds = cache.ComputeWorldBound(root).ComputeAlignedRange()
    minimum = bounds.GetMin()
    maximum = bounds.GetMax()
    bounds_min = (float(minimum[0]), float(minimum[1]), float(minimum[2]))
    bounds_max = (float(maximum[0]), float(maximum[1]), float(maximum[2]))
    handles: list[dict[str, Any]] = []
    joints: list[dict[str, Any]] = []
    centers: list[tuple[float, float, float]] = []
    for prim in stage.Traverse():
        lowered = prim.GetName().casefold()
        if "handle" in lowered and prim.IsA(UsdGeom.Xformable):
            handle_bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
            midpoint = handle_bounds.GetMidpoint()
            center = (float(midpoint[0]), float(midpoint[1]), float(midpoint[2]))
            centers.append(center)
            handles.append({"prim_path": str(prim.GetPath()), "center_m": center})
        if prim.IsA(UsdPhysics.RevoluteJoint) or prim.IsA(UsdPhysics.PrismaticJoint):
            joint = UsdPhysics.Joint(prim)
            body0 = [str(item) for item in joint.GetBody0Rel().GetTargets()]
            body1 = [str(item) for item in joint.GetBody1Rel().GetTargets()]
            lower = prim.GetAttribute("physics:lowerLimit").Get()
            upper = prim.GetAttribute("physics:upperLimit").Get()
            joints.append(
                {
                    "prim_path": str(prim.GetPath()),
                    "joint_type": prim.GetTypeName(),
                    "axis": prim.GetAttribute("physics:axis").Get(),
                    "lower_limit": float(lower) if lower is not None else None,
                    "upper_limit": float(upper) if upper is not None else None,
                    "body0": body0,
                    "body1": body1,
                }
            )
    if not handles:
        raise ValueError("USD articulation has no handle prims")
    if not joints:
        raise ValueError("USD articulation has no revolute or prismatic joints")
    axis, confidence = infer_exposed_axis(bounds_min, bounds_max, centers)
    bindings = {
        "schema_version": "1.0",
        "asset_id": asset_id,
        "asset_uri": str(asset_path),
        "asset_sha256": asset_sha256,
        "default_prim": str(root.GetPath()),
        "bounds_min_m": bounds_min,
        "bounds_max_m": bounds_max,
        "operation_front_axis": axis,
        "handles": handles,
        "joints": joints,
    }
    source_uri = str(asset_path)
    note = f"{len(handles)} handle prim(s) lie on {axis}; {len(joints)} movable joint(s) bind doors"
    evidence = [
        FrontEvidence(
            evidence_id=f"usd-handle:{asset_sha256}",
            kind="handle",
            target="functional_front",
            axis=axis,
            confidence=confidence,
            source_uri=source_uri,
            source_hash=asset_sha256,
            note=note,
        ),
        FrontEvidence(
            evidence_id=f"usd-articulation:{asset_sha256}",
            kind="articulation",
            target="functional_front",
            axis=axis,
            confidence=max(0.0, confidence - 0.03),
            source_uri=source_uri,
            source_hash=asset_sha256,
            note=note,
        ),
        FrontEvidence(
            evidence_id=f"usd-handle-visual:{asset_sha256}",
            kind="geometry",
            target="visual_front",
            axis=axis,
            confidence=max(0.0, confidence - 0.05),
            source_uri=source_uri,
            source_hash=asset_sha256,
            note="visible handles and door panels define the visual front",
        ),
        FrontEvidence(
            evidence_id=f"usd-operation-back:{asset_sha256}",
            kind="articulation",
            target="back_axis",
            axis=OPPOSITE[axis],
            confidence=max(0.0, confidence - 0.03),
            source_uri=source_uri,
            source_hash=asset_sha256,
            note="back axis is opposite the handle operation side",
        ),
    ]
    return evidence, json.loads(json.dumps(bindings))
