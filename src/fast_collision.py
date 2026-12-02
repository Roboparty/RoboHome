"""Vectorized 2D/3D AABB/OBB collision pre-screening and local NVMe geometry cache.

Targets the dominant CPU bottleneck in RoboHome's `prepare` and `execute` layout-search
stages (which account for ~98% of scene generation time) by batching candidate collision
and support-surface checks in NumPy and caching mesh bounds/digests on local NVMe storage.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import numpy as np


def batch_aabb_overlaps(
    candidates_lo: np.ndarray,
    candidates_hi: np.ndarray,
    obstacles_lo: np.ndarray,
    obstacles_hi: np.ndarray,
    *,
    margin_m: float = 0.0,
) -> np.ndarray:
    """Return boolean (C, M) matrix where entry (i, j) is True iff candidate i overlaps obstacle j."""
    c_lo = np.asarray(candidates_lo, dtype=np.float64).reshape(-1, 3) - float(margin_m)
    c_hi = np.asarray(candidates_hi, dtype=np.float64).reshape(-1, 3) + float(margin_m)
    o_lo = np.asarray(obstacles_lo, dtype=np.float64).reshape(-1, 3)
    o_hi = np.asarray(obstacles_hi, dtype=np.float64).reshape(-1, 3)
    if len(c_lo) == 0 or len(o_lo) == 0:
        return np.zeros((len(c_lo), len(o_lo)), dtype=bool)
    sep = (c_hi[:, None, :] <= o_lo[None, :, :]) | (c_lo[:, None, :] >= o_hi[None, :, :])
    return ~np.any(sep, axis=2)


def batch_obb2d_sat_overlaps(
    cand_centers: np.ndarray,
    cand_half_extents: np.ndarray,
    cand_yaws: np.ndarray,
    obs_centers: np.ndarray,
    obs_half_extents: np.ndarray,
    obs_yaws: np.ndarray,
    *,
    margin_m: float = 0.0,
) -> np.ndarray:
    """Exact vectorized 2D Separating Axis Theorem (SAT) overlap test for (C,) candidates vs (M,) obstacles."""
    cc = np.asarray(cand_centers, dtype=np.float64).reshape(-1, 2)
    ch = np.asarray(cand_half_extents, dtype=np.float64).reshape(-1, 2) + float(margin_m)
    cy = np.asarray(cand_yaws, dtype=np.float64).reshape(-1)
    oc = np.asarray(obs_centers, dtype=np.float64).reshape(-1, 2)
    oh = np.asarray(obs_half_extents, dtype=np.float64).reshape(-1, 2)
    oy = np.asarray(obs_yaws, dtype=np.float64).reshape(-1)
    C, M = len(cc), len(oc)
    if C == 0 or M == 0:
        return np.zeros((C, M), dtype=bool)

    c_cos, c_sin = np.cos(cy), np.sin(cy)
    o_cos, o_sin = np.cos(oy), np.sin(oy)
    # Local basis vectors (C, 2, 2) and (M, 2, 2): axis 0 = (cos, sin), axis 1 = (-sin, cos)
    c_axes = np.stack([np.stack([c_cos, c_sin], axis=-1), np.stack([-c_sin, c_cos], axis=-1)], axis=1)
    o_axes = np.stack([np.stack([o_cos, o_sin], axis=-1), np.stack([-o_sin, o_cos], axis=-1)], axis=1)

    delta = cc[:, None, :] - oc[None, :, :]  # (C, M, 2)
    overlaps = np.ones((C, M), dtype=bool)

    # Test 2 axes of candidate and 2 axes of obstacle
    for a_idx in range(2):
        axis_c = c_axes[:, a_idx, :]  # (C, 2)
        dist = np.abs(np.einsum('cmk,ck->cm', delta, axis_c))
        proj_c = ch[:, a_idx][:, None]
        proj_o = (
            oh[None, :, 0] * np.abs(np.einsum('ck,mk->cm', axis_c, o_axes[:, 0, :]))
            + oh[None, :, 1] * np.abs(np.einsum('ck,mk->cm', axis_c, o_axes[:, 1, :]))
        )
        overlaps &= (dist < (proj_c + proj_o))

    for a_idx in range(2):
        axis_o = o_axes[:, a_idx, :]  # (M, 2)
        dist = np.abs(np.einsum('cmk,mk->cm', delta, axis_o))
        proj_o = oh[None, :, a_idx]
        proj_c = (
            ch[:, 0][:, None] * np.abs(np.einsum('ck,mk->cm', c_axes[:, 0, :], axis_o))
            + ch[:, 1][:, None] * np.abs(np.einsum('ck,mk->cm', c_axes[:, 1, :], axis_o))
        )
        overlaps &= (dist < (proj_c + proj_o))

    return overlaps


class LocalGeometryCache:
    """Fast local-NVMe JSON/digest cache avoiding repeated NAS stat/parse during layout search."""

    def __init__(self, cache_dir: str | Path | None = None):
        root = cache_dir or os.environ.get('RHG_FAST_CACHE')
        self.root = Path(root) if root else None
        self._mem: dict[str, Any] = {}
        if self.root is not None:
            self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _key_for(path: Path) -> str:
        st = path.stat()
        raw = f'{path.resolve()}|{st.st_size}|{st.st_mtime_ns}'.encode('utf-8')
        return hashlib.sha256(raw).hexdigest()[:24]

    def get(self, path: Path) -> Any | None:
        key = self._key_for(path)
        if key in self._mem:
            return self._mem[key]
        if self.root is not None:
            f = self.root / f'{key}.json'
            if f.is_file():
                try:
                    val = json.loads(f.read_text(encoding='utf-8'))
                    self._mem[key] = val
                    return val
                except Exception:
                    return None
        return None

    def put(self, path: Path, value: Any) -> None:
        key = self._key_for(path)
        self._mem[key] = value
        if self.root is not None:
            f = self.root / f'{key}.json'
            tmp = f.with_suffix('.tmp')
            try:
                tmp.write_text(json.dumps(value), encoding='utf-8')
                tmp.replace(f)
            except OSError:
                pass
