"""Export a RoboHome scene to simulation-ready OpenUSD (UsdPhysics) and MuJoCo MJCF.

Key guarantees:
  1. Complete static environment collision: floors, walls, window frames, and door frames are
     always exported so robots and objects rest on solid ground and respect room walls/doorways.
  2. Oriented multi-part box proxy decomposition for furniture: aligns meshes in 2D PCA frame,
     separates tabletops from lower leg clusters (excluding under-table aprons so knee clearance
     is preserved), separates chair seats from rear backrests (excluding armrests), and preserves
     open shelf bays. Closed cabinets/fridges honestly use a single oriented box proxy.
  3. True physically bound articulations only: separate movable door leaves (`door_leaf__*`) are
     exported with RigidBodyAPI, ArticulationRootAPI, and RevoluteJoint (valid body0/body1 +
     DriveAPI passing RoboHome's native articulation inspector) in USD, and matching `<body/>` +
     `<joint type="hinge"/>` in MJCF. Static unsegmented furniture (e.g. closed fridges/wardrobes)
     is recorded separately under `articulation_hints` and never faked as dangling USD joints.
  4. Mesh-derived horizontal support surfaces & multiphysics ROIs: computes planar deck height
     and occupied 2D cells from upward-facing triangles with token-aware category filtering
     (never matching lamps/beds/chairs as tableware surfaces).
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from ovrtx_render import load_binary_mesh_archive, load_export_json, normalize_rooms, read_part_mesh

ARCH_COLLECTIONS = frozenset({'01_Floors', '02_Walls_Lower', '06_Windows'})

ARTICULATION_HINT_TOKENS: dict[str, tuple[str, tuple[float, float], str]] = {
    'refrigerator': ('revolute', (0.0, 110.0), 'door'),
    'fridge': ('revolute', (0.0, 110.0), 'door'),
    'cabinet': ('revolute', (0.0, 100.0), 'door'),
    'wardrobe': ('revolute', (0.0, 100.0), 'door'),
    'dresser': ('prismatic', (0.0, 0.35), 'drawer'),
    'nightstand': ('prismatic', (0.0, 0.28), 'drawer'),
}

SURFACE_ALLOW_TOKENS = frozenset({
    'table', 'counter', 'countertop', 'desk', 'nightstand', 'dresser',
    'island', 'console', 'work', 'occasional', 'sideboard', 'dining', 'coffee',
})

SURFACE_BLOCK_TOKENS = frozenset({
    'lamp', 'light', 'shade', 'chandelier', 'sconce',
    'bed', 'mattress', 'pillow',
    'chair', 'seating', 'sofa', 'couch', 'stool', 'bench', 'armchair', 'ottoman',
    'toilet', 'shower', 'bathtub', 'tub', 'sink', 'basin',
    'stove', 'cooktop', 'oven', 'microwave', 'hood',
    'tv', 'television', 'monitor', 'screen',
    'plant', 'greenery', 'flower', 'rug', 'carpet', 'curtain', 'mirror', 'frame',
    'wardrobe', 'fridge', 'refrigerator', 'door', 'window', 'wall', 'floor', 'ceiling',
})


def _tokens(text: str | None) -> set[str]:
    return {t for t in re.split(r'[^a-z0-9]+', str(text or '').lower()) if t}


def _safe_name(text: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_]+', '_', str(text)).strip('_')
    if not cleaned:
        return 'item'
    if cleaned[0].isdigit():
        cleaned = 'n_' + cleaned
    return cleaned


def _rot2d(xy: np.ndarray, yaw_rad: float) -> np.ndarray:
    c, s = math.cos(yaw_rad), math.sin(yaw_rad)
    r = np.array([[c, -s], [s, c]], dtype=np.float64)
    return xy @ r.T


def _estimate_pca_yaw(pts: np.ndarray) -> float:
    """Estimate principal XY yaw angle; snap near-axis-aligned shapes (< 4 deg) to 0."""
    xy = np.asarray(pts[:, :2], dtype=np.float64)
    if len(xy) < 4:
        return 0.0
    centered = xy - xy.mean(axis=0, keepdims=True)
    cov = np.cov(centered, rowvar=False)
    if not np.all(np.isfinite(cov)):
        return 0.0
    eigvals, eigvecs = np.linalg.eigh(cov)
    if eigvals[1] <= 1e-8 or (eigvals[1] - eigvals[0]) / max(eigvals[1], 1e-8) < 0.05:
        return 0.0
    principal = eigvecs[:, 1]
    yaw = math.atan2(float(principal[1]), float(principal[0]))
    # Canonicalize yaw to [-pi/4, pi/4) so boxes have consistent orientation
    while yaw >= math.pi / 4.0:
        yaw -= math.pi / 2.0
    while yaw < -math.pi / 4.0:
        yaw += math.pi / 2.0
    if abs(yaw) < math.radians(4.0):
        return 0.0
    return float(yaw)


def _box_from_local_bounds(
    part_name: str,
    local_lo: np.ndarray,
    local_hi: np.ndarray,
    pivot_xy: np.ndarray,
    yaw_rad: float,
) -> dict[str, Any]:
    local_center = 0.5 * (local_lo + local_hi)
    half_extents = np.maximum(0.5 * (local_hi - local_lo), 0.005)
    world_xy = _rot2d(local_center[:2][None, :], yaw_rad)[0] + pivot_xy
    center = np.array([world_xy[0], world_xy[1], local_center[2]], dtype=np.float64)

    # Compute exact world AABB of oriented box for manifest queries
    c, s = abs(math.cos(yaw_rad)), abs(math.sin(yaw_rad))
    wx = c * half_extents[0] + s * half_extents[1]
    wy = s * half_extents[0] + c * half_extents[1]
    w_lo = [float(center[0] - wx), float(center[1] - wy), float(center[2] - half_extents[2])]
    w_hi = [float(center[0] + wx), float(center[1] + wy), float(center[2] + half_extents[2])]
    return {
        'part': part_name,
        'center': [round(float(x), 5) for x in center],
        'half_extents': [round(float(x), 5) for x in half_extents],
        'yaw_rad': round(float(yaw_rad), 5),
        'lo': [round(x, 5) for x in w_lo],
        'hi': [round(x, 5) for x in w_hi],
    }


def _xy_connected_clusters(xy: np.ndarray, cell_size: float = 0.05) -> list[np.ndarray]:
    """Group 2D points into 8-connected grid clusters (separates distinct table legs cleanly)."""
    if len(xy) == 0:
        return []
    origin = xy.min(axis=0)
    grid = np.floor((xy - origin) / cell_size).astype(np.int64)
    cell_to_indices: dict[tuple[int, int], list[int]] = {}
    for idx, (gx, gy) in enumerate(grid):
        cell_to_indices.setdefault((int(gx), int(gy)), []).append(idx)

    visited: set[tuple[int, int]] = set()
    clusters: list[np.ndarray] = []
    for cell in cell_to_indices:
        if cell in visited:
            continue
        stack = [cell]
        visited.add(cell)
        idxs: list[int] = []
        while stack:
            cx, cy = stack.pop()
            idxs.extend(cell_to_indices[(cx, cy)])
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nb = (cx + dx, cy + dy)
                    if nb in cell_to_indices and nb not in visited:
                        visited.add(nb)
                        stack.append(nb)
        clusters.append(np.asarray(idxs, dtype=np.int64))
    clusters.sort(key=len, reverse=True)
    return clusters


def _upward_deck_z(
    verts: np.ndarray,
    faces: np.ndarray | None,
    z_min: float,
    z_max: float,
    *,
    bin_m: float = 0.02,
) -> tuple[float | None, np.ndarray | None, np.ndarray | None]:
    """Find dominant horizontal upward-facing surface height, vertices, and triangles (N, 3, 2) in [z_min, z_max]."""
    pts = np.asarray(verts, dtype=np.float64)
    if len(pts) == 0:
        return None, None, None

    if faces is not None and len(faces) > 0:
        f = np.asarray(faces, dtype=np.int64)
        valid = (f[:, 0] < len(pts)) & (f[:, 1] < len(pts)) & (f[:, 2] < len(pts)) & (f[:, 0] >= 0)
        f = f[valid]
        if len(f) > 0:
            v0, v1, v2 = pts[f[:, 0]], pts[f[:, 1]], pts[f[:, 2]]
            cross = np.cross(v1 - v0, v2 - v0)
            areas = 0.5 * np.linalg.norm(cross, axis=1)
            nz = np.divide(cross[:, 2], np.maximum(2.0 * areas, 1e-12))
            z_cent = (v0[:, 2] + v1[:, 2] + v2[:, 2]) / 3.0
            mask = (areas > 1e-5) & (np.abs(nz) > 0.85) & (z_cent >= z_min) & (z_cent <= z_max)
            up_mask = mask & (nz > 0.85)
            use_mask = up_mask if np.any(up_mask) else mask
            if np.any(use_mask):
                uz = z_cent[use_mask]
                ua = areas[use_mask]
                fine_bin = min(bin_m, 0.008)
                bins = np.floor((uz - z_min) / fine_bin).astype(np.int64)
                bin_area: dict[int, float] = {}
                for b, a in zip(bins, ua):
                    bin_area[int(b)] = bin_area.get(int(b), 0.0) + float(a)
                # Anchor on the largest-area planar deck first (preserves primary desk under a smaller upper hutch),
                # then promote only within a tight countertop-slab neighborhood (<= 45 mm above peak) so an exposed
                # countertop slab is never averaged down with a hidden cabinet top directly underneath it.
                peak_bin = max(bin_area, key=bin_area.get)
                peak_area = bin_area[peak_bin]
                max_slab_bins = max(1, int(math.ceil(0.045 / fine_bin)))
                nearby = [
                    b for b, a in bin_area.items()
                    if peak_bin <= b <= peak_bin + max_slab_bins and a >= 0.45 * peak_area
                ]
                best_bin = max(nearby) if nearby else peak_bin
                band_lo = z_min + (best_bin - 0.25) * fine_bin
                band_hi = z_min + (best_bin + 1.25) * fine_bin
                in_band = use_mask & (z_cent >= band_lo) & (z_cent <= band_hi)
                deck_z = float(np.average(z_cent[in_band], weights=areas[in_band]))
                deck_verts = np.vstack([v0[in_band], v1[in_band], v2[in_band]])
                deck_tris_xy = np.stack([v0[in_band, :2], v1[in_band, :2], v2[in_band, :2]], axis=1)
                return deck_z, deck_verts, deck_tris_xy

    in_z = pts[(pts[:, 2] >= z_min) & (pts[:, 2] <= z_max)]
    if len(in_z) < 4:
        return None, None, None
    bins = np.floor((in_z[:, 2] - z_min) / bin_m).astype(np.int64)
    uniq, counts = np.unique(bins, return_counts=True)
    best_idx = int(np.lexsort((uniq, counts))[-1])
    best_bin = int(uniq[best_idx])
    band = in_z[(in_z[:, 2] >= z_min + (best_bin - 0.5) * bin_m) & (in_z[:, 2] <= z_min + (best_bin + 1.5) * bin_m)]
    if len(band) == 0:
        return None, None, None
    return float(np.median(band[:, 2])), band, None


def decompose_furniture_boxes(
    verts: np.ndarray,
    category: str,
    *,
    faces: np.ndarray | None = None,
    max_parts: int = 8,
) -> list[dict[str, Any]]:
    """Decompose furniture into oriented multi-part box proxies preserving functional clearances.

    - Tables / desks: top slab + connected-component lower leg clusters (excludes under-table
      aprons/skirts so knee clearance remains unobstructed).
    - Chairs / armchairs / sofas: seat+base below seat plane + rear backrest strip strictly
      above armrest height (keeps sitting zone clear).
    - Shelves / bookcases: thin back + side panels + horizontal shelf tiers (keeps bays open).
    - Closed cabinets / wardrobes / fridges / other: single oriented box proxy (`body`).
    """
    pts = np.asarray(verts, dtype=np.float64)
    if len(pts) == 0:
        return []
    lo_w = pts.min(axis=0)
    hi_w = pts.max(axis=0)
    if np.any((hi_w - lo_w) < 1e-4):
        return []

    yaw = _estimate_pca_yaw(pts)
    pivot = 0.5 * (lo_w[:2] + hi_w[:2])
    lxy = _rot2d(pts[:, :2] - pivot, -yaw)
    lpts = np.column_stack([lxy, pts[:, 2]])
    lo = lpts.min(axis=0)
    hi = lpts.max(axis=0)
    span = hi - lo

    toks = _tokens(category)

    # 1. Tables / desks: tabletop slab + lower-leg clusters (apron-safe)
    if toks & {'table', 'desk', 'work', 'occasional'} and not (toks & {'lamp', 'light'}):
        deck_z, _, _ = _upward_deck_z(lpts, faces, lo[2] + 0.50 * span[2], hi[2])
        slab_thick = min(0.08, max(0.035, 0.10 * span[2]))
        z_slab_lo = (deck_z - slab_thick) if deck_z is not None else (hi[2] - slab_thick)
        z_slab_lo = max(lo[2] + 0.45 * span[2], min(z_slab_lo, hi[2] - 0.02))
        top_pts = lpts[lpts[:, 2] >= z_slab_lo]

        boxes: list[dict[str, Any]] = []
        if len(top_pts) >= 4:
            boxes.append(_box_from_local_bounds('tabletop', top_pts.min(0), top_pts.max(0), pivot, yaw))

        # Sample strictly lower 65% of under-slab height to exclude aprons/skirts
        leg_sample_z_max = lo[2] + 0.65 * (z_slab_lo - lo[2])
        leg_pts = lpts[lpts[:, 2] <= leg_sample_z_max]
        if len(leg_pts) >= 4:
            clusters = _xy_connected_clusters(leg_pts[:, :2], cell_size=0.06)
            for idx, idxs in enumerate(clusters[: max(1, max_parts - len(boxes))]):
                sub = leg_pts[idxs]
                if len(sub) < 2:
                    continue
                c_lo = np.array([sub[:, 0].min(), sub[:, 1].min(), lo[2]], dtype=np.float64)
                c_hi = np.array([sub[:, 0].max(), sub[:, 1].max(), z_slab_lo], dtype=np.float64)
                boxes.append(_box_from_local_bounds(f'leg_{idx}', c_lo, c_hi, pivot, yaw))
        if boxes:
            return boxes[:max_parts]

    # 2. Chairs / armchairs / sofas / stools: seat+base + rear backrest strip (armrest-safe)
    if toks & {'chair', 'seating', 'sofa', 'couch', 'stool', 'armchair'}:
        seat_z, _, _ = _upward_deck_z(lpts, faces, lo[2] + 0.25 * span[2], lo[2] + 0.62 * span[2])
        if seat_z is None:
            seat_z = lo[2] + 0.48 * span[2]
        z_seat_hi = min(hi[2] - 0.05, seat_z + 0.03)
        lower = lpts[lpts[:, 2] <= z_seat_hi]
        # Sample strictly upper backrest (> seat + 25% total height) so armrests never bloat backrest
        z_back_sample = seat_z + max(0.18, 0.25 * span[2])
        upper_core = lpts[lpts[:, 2] >= z_back_sample]
        if len(upper_core) < 4:
            upper_core = lpts[lpts[:, 2] > z_seat_hi]

        boxes = []
        if len(lower) >= 4:
            boxes.append(_box_from_local_bounds('seat_and_base', lower.min(0), lower.max(0), pivot, yaw))
        if len(upper_core) >= 4:
            b_lo = np.array([upper_core[:, 0].min(), upper_core[:, 1].min(), z_seat_hi], dtype=np.float64)
            b_hi = np.array([upper_core[:, 0].max(), upper_core[:, 1].max(), hi[2]], dtype=np.float64)
            boxes.append(_box_from_local_bounds('backrest', b_lo, b_hi, pivot, yaw))
        if boxes:
            return boxes[:max_parts]

    # 3. Open shelves / bookcases / racks: thin side walls + thin horizontal shelves (preserves cavities)
    if (toks & {'shelf', 'shelves', 'shelving', 'bookshelf', 'bookcase', 'rack'}) or any(
        t.endswith(('shelf', 'shelves')) for t in toks
    ):
        t = min(0.04, 0.08 * min(span[0], span[1]))
        boxes = [
            _box_from_local_bounds('side_left', lo, np.array([lo[0] + t, hi[1], hi[2]]), pivot, yaw),
            _box_from_local_bounds('side_right', np.array([hi[0] - t, lo[1], lo[2]]), hi, pivot, yaw),
            _box_from_local_bounds('bottom_slab', lo, np.array([hi[0], hi[1], lo[2] + t]), pivot, yaw),
            _box_from_local_bounds('top_slab', np.array([lo[0], lo[1], hi[2] - t]), hi, pivot, yaw),
        ]
        n_mid = min(max_parts - len(boxes), max(0, int(round(span[2] / 0.42)) - 1))
        for m_idx in range(1, n_mid + 1):
            mz = lo[2] + (m_idx / (n_mid + 1)) * span[2]
            boxes.append(
                _box_from_local_bounds(
                    f'shelf_{m_idx}',
                    np.array([lo[0] + t, lo[1], mz - 0.5 * t]),
                    np.array([hi[0] - t, hi[1], mz + 0.5 * t]),
                    pivot,
                    yaw,
                )
            )
        return boxes[:max_parts]

    # 4. Closed furniture (cabinets, fridges, wardrobes, beds, appliances): single oriented box proxy
    return [_box_from_local_bounds('body', lo, hi, pivot, yaw)]


def _extract_surface_cells(
    deck_verts: np.ndarray,
    deck_tris_xy: np.ndarray | None = None,
    cell_size_m: float = 0.05,
) -> tuple[list[float], list[list[int]]]:
    """Rasterize upward-facing deck triangles (or vertices) onto an occupied 2D cell grid."""
    xy = np.asarray(deck_verts[:, :2], dtype=np.float64)
    origin = xy.min(axis=0)
    cells: set[tuple[int, int]] = set()

    if deck_tris_xy is not None and len(deck_tris_xy) > 0:
        for tri in deck_tris_xy:
            a, b, c = tri[0], tri[1], tri[2]
            t_lo = np.minimum(np.minimum(a, b), c)
            t_hi = np.maximum(np.maximum(a, b), c)
            ix0 = int(math.floor((t_lo[0] - origin[0]) / cell_size_m))
            iy0 = int(math.floor((t_lo[1] - origin[1]) / cell_size_m))
            ix1 = int(math.floor((t_hi[0] - origin[0]) / cell_size_m))
            iy1 = int(math.floor((t_hi[1] - origin[1]) / cell_size_m))
            v0 = c - a
            v1 = b - a
            dot00 = float(np.dot(v0, v0))
            dot01 = float(np.dot(v0, v1))
            dot11 = float(np.dot(v1, v1))
            denom = dot00 * dot11 - dot01 * dot01
            if abs(denom) < 1e-12:
                continue
            inv_d = 1.0 / denom
            xs = origin[0] + (np.arange(ix0, ix1 + 1, dtype=np.float64) + 0.5) * cell_size_m
            ys = origin[1] + (np.arange(iy0, iy1 + 1, dtype=np.float64) + 0.5) * cell_size_m
            gx, gy = np.meshgrid(xs, ys, indexing='ij')
            px = gx - a[0]
            py = gy - a[1]
            dot02 = px * v0[0] + py * v0[1]
            dot12 = px * v1[0] + py * v1[1]
            u = (dot11 * dot02 - dot01 * dot12) * inv_d
            v = (dot00 * dot12 - dot01 * dot02) * inv_d
            inside = (u >= -1e-4) & (v >= -1e-4) & (u + v <= 1.0 + 1e-4)
            ii, jj = np.nonzero(inside)
            for di, dj in zip(ii, jj):
                cells.add((ix0 + int(di), iy0 + int(dj)))

    if not cells:
        idx = np.floor((xy - origin) / cell_size_m).astype(np.int64)
        for a, b in np.unique(idx, axis=0):
            cells.add((int(a), int(b)))

    return [round(float(origin[0]), 4), round(float(origin[1]), 4)], [[cx, cy] for cx, cy in sorted(cells)]


def extract_support_surfaces_and_rois(
    entities: list[dict[str, Any]],
    entity_geometry: dict[str, tuple[np.ndarray, np.ndarray | None]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Identify true horizontal manipulable tabletop surfaces and Local-ROI multiphysics zones."""
    surfaces: list[dict[str, Any]] = []
    rois: list[dict[str, Any]] = []
    geom_map = entity_geometry or {}

    for ent in entities:
        if ent.get('is_arch') or ent.get('is_door_part'):
            continue
        eid = str(ent['entity_id'])
        cat = str(ent.get('category') or '').lower()
        toks = _tokens(cat) | _tokens(eid)
        lo = np.asarray(ent['lo'], dtype=np.float64)
        hi = np.asarray(ent['hi'], dtype=np.float64)
        span = hi - lo
        area = float(span[0] * span[1])

        verts, faces = geom_map.get(eid, (None, None))

        # Separate bed ROI handling: strict token match, never a tableware clutter surface
        if 'bed' in toks and not (toks & {'nightstand', 'bedside', 'lamp', 'light', 'wardrobe', 'chair', 'desk', 'table'}):
            if area >= 0.80:
                mattress_z = None
                if verts is not None:
                    mattress_z, _, _ = _upward_deck_z(verts, faces, lo[2] + 0.20, min(hi[2], 0.85))
                z_surf = mattress_z if mattress_z is not None else min(float(hi[2]), 0.60)
                rois.append({
                    'name': f'roi_{eid}',
                    'entity_id': eid,
                    'category': cat,
                    'multiphysics_kind': 'cloth_bedding',
                    'bounds_min': [round(float(lo[0] - 0.10), 4), round(float(lo[1] - 0.10), 4), round(z_surf - 0.05, 4)],
                    'bounds_max': [round(float(hi[0] + 0.10), 4), round(float(hi[1] + 0.10), 4), round(z_surf + 0.45, 4)],
                })
            continue

        # Exclude non-tabletop items (lamps, chairs, stoves, beds, appliances, etc.)
        if toks & SURFACE_BLOCK_TOKENS:
            continue
        if not (toks & SURFACE_ALLOW_TOKENS):
            continue

        deck_z: float | None = None
        deck_verts: np.ndarray | None = None
        deck_tris_xy: np.ndarray | None = None
        if verts is not None:
            deck_z, deck_verts, deck_tris_xy = _upward_deck_z(
                verts, faces, max(0.30, float(lo[2]) + 0.25), min(1.25, float(hi[2]) + 0.01)
            )

        z_top = float(deck_z) if deck_z is not None else float(hi[2])
        if deck_verts is not None and len(deck_verts) >= 4:
            d_lo = deck_verts[:, :2].min(axis=0)
            d_hi = deck_verts[:, :2].max(axis=0)
            eff_area = float((d_hi[0] - d_lo[0]) * (d_hi[1] - d_lo[1]))
            bounds_xy = [float(d_lo[0]), float(d_lo[1]), float(d_hi[0]), float(d_hi[1])]
            origin_xy, cells = _extract_surface_cells(deck_verts, deck_tris_xy, cell_size_m=0.05)
        else:
            eff_area = area
            bounds_xy = [float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])]
            origin_xy, cells = None, None

        if eff_area >= 0.10 and 0.30 <= z_top <= 1.25:
            surf_rec: dict[str, Any] = {
                'entity_id': eid,
                'category': cat,
                'room_id': ent.get('room_id', ''),
                'z_top_m': round(z_top, 4),
                'bounds_xy_m': [round(v, 4) for v in bounds_xy],
                'area_m2': round(eff_area, 4),
            }
            if origin_xy is not None and cells is not None:
                surf_rec['cell_size_m'] = 0.05
                surf_rec['cell_origin_xy_m'] = origin_xy
                surf_rec['occupied_cells'] = cells
            surfaces.append(surf_rec)

            # Multiphysics ROI for large work/dining/kitchen surfaces
            roi_kind = None
            z_pad = 0.40
            if toks & {'kitchen', 'counter', 'countertop', 'island'}:
                roi_kind, z_pad = 'fluid_or_utensil', 0.50
            elif 'dining' in toks:
                roi_kind, z_pad = 'cloth_or_fluid', 0.45
            elif 'coffee' in toks:
                roi_kind, z_pad = 'cloth_or_clutter', 0.35
            elif toks & {'desk', 'work'}:
                roi_kind, z_pad = 'clutter_or_cable', 0.40
            if roi_kind and eff_area >= 0.25:
                rois.append({
                    'name': f'roi_{eid}',
                    'entity_id': eid,
                    'category': cat,
                    'multiphysics_kind': roi_kind,
                    'bounds_min': [round(bounds_xy[0] - 0.10, 4), round(bounds_xy[1] - 0.10, 4), round(z_top - 0.05, 4)],
                    'bounds_max': [round(bounds_xy[2] + 0.10, 4), round(bounds_xy[3] + 0.10, 4), round(z_top + z_pad, 4)],
                })

    return surfaces, rois


def build_articulation_hint(ent: dict[str, Any]) -> dict[str, Any] | None:
    """Emit a non-actuated metadata hint for static unsegmented articulated-category furniture."""
    if ent.get('is_arch') or ent.get('is_door_part'):
        return None
    cat = str(ent.get('category') or '').lower()
    toks = _tokens(cat) | _tokens(ent.get('entity_id'))
    if toks & {'lamp', 'light', 'chair', 'seating', 'table', 'desk'}:
        return None
    matched = None
    for key, spec in ARTICULATION_HINT_TOKENS.items():
        if key in toks:
            matched = spec
            break
    if matched is None:
        return None
    jtype, limits, part_kind = matched
    return {
        'entity_id': ent['entity_id'],
        'category': cat,
        'hint_name': f"{ent['entity_id']}_{part_kind}_hint",
        'joint_type': jtype,
        'suggested_limits': list(limits),
        'mode': 'static_hint_only',
        'reason': 'source mesh is a single rigid asset without segmented door/drawer sub-bodies',
    }


def _extract_real_doors(
    parts: list[dict[str, Any]],
    export_dir: Path,
    bin_archive: dict[str, np.ndarray] | None,
) -> tuple[list[dict[str, Any]], set[int]]:
    """Extract genuine segmented movable door leaves paired with their hinge pin and handle."""
    leaf_groups: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    pin_by_door: dict[str, list[dict[str, Any]]] = {}
    handle_by_door: dict[str, list[dict[str, Any]]] = {}
    detail_by_door: dict[str, list[tuple[int, dict[str, Any]]]] = {}

    for idx, p in enumerate(parts):
        obj = str(p.get('object') or '')
        if obj.startswith('door_leaf__'):
            door_id = obj[len('door_leaf__'):]
            leaf_groups.setdefault(door_id, []).append((idx, p))
        elif obj.startswith('door_hinge_pin__'):
            door_id = obj[len('door_hinge_pin__'):]
            pin_by_door.setdefault(door_id, []).append(p)
        elif obj.startswith('door_handle__'):
            door_id = obj[len('door_handle__'):]
            handle_by_door.setdefault(door_id, []).append(p)
        elif obj.startswith('door_leaf_detail__'):
            # e.g. door_leaf_detail__door__entry__dining_0_0_0 -> door__entry__dining
            rest = obj[len('door_leaf_detail__'):]
            m = re.match(r'^(.+?)(?:_\d+)+$', rest)
            door_id = m.group(1) if m else rest
            detail_by_door.setdefault(door_id, []).append((idx, p))

    consumed_indices: set[int] = set()
    doors: list[dict[str, Any]] = []

    for door_id in sorted(leaf_groups):
        leaf_entries = leaf_groups[door_id]
        all_v = []
        for idx, p in leaf_entries:
            V, _, _, _ = read_part_mesh(export_dir, p, bin_archive=bin_archive)
            if len(V) > 0:
                all_v.append(V)
                consumed_indices.add(idx)
        for idx, _ in detail_by_door.get(door_id, []):
            consumed_indices.add(idx)
        if not all_v:
            continue
        verts = np.vstack(all_v).astype(np.float64)
        lo, hi = verts.min(axis=0), verts.max(axis=0)
        center = 0.5 * (lo + hi)
        half_extents = np.maximum(0.5 * (hi - lo), 0.01)

        # Determine exact hinge pivot from door_hinge_pin__* when present
        pins = pin_by_door.get(door_id) or []
        if pins:
            p_lo = np.min([p['lo'] for p in pins], axis=0)
            p_hi = np.max([p['hi'] for p in pins], axis=0)
            hinge = np.array([
                0.5 * (p_lo[0] + p_hi[0]),
                0.5 * (p_lo[1] + p_hi[1]),
                float(center[2]),
            ], dtype=np.float64)
        else:
            # Fallback: midpoint of the thin edge at min-X or min-Y
            if half_extents[0] >= half_extents[1]:
                hinge = np.array([lo[0], center[1], center[2]], dtype=np.float64)
            else:
                hinge = np.array([center[0], lo[1], center[2]], dtype=np.float64)

        handles = handle_by_door.get(door_id) or []
        if handles:
            h_lo = np.min([p['lo'] for p in handles], axis=0)
            h_hi = np.max([p['hi'] for p in handles], axis=0)
            handle_xyz = 0.5 * (h_lo + h_hi)
        else:
            # Opposite edge from hinge at 1.0 m height
            handle_xyz = 2.0 * center - hinge
            handle_xyz[2] = float(lo[2] + 0.45 * (hi[2] - lo[2]))

        # Mass from wood door volume (~550 kg/m^3, clamped to realistic [8, 35] kg)
        vol = float(8.0 * half_extents[0] * half_extents[1] * half_extents[2])
        mass_kg = float(np.clip(vol * 550.0, 8.0, 35.0))

        doors.append({
            'door_id': door_id,
            'entity_id': door_id,
            'joint_name': f'{_safe_name(door_id)}_hinge',
            'joint_type': 'revolute',
            'axis': 'Z',
            'limits_deg': [-95.0, 95.0],
            'limits_rad': [round(math.radians(-95.0), 5), round(math.radians(95.0), 5)],
            'anchor_xyz_m': [round(float(x), 5) for x in hinge],
            'handle_xyz_m': [round(float(x), 5) for x in handle_xyz],
            'leaf_center_xyz_m': [round(float(x), 5) for x in center],
            'leaf_half_extents_m': [round(float(x), 5) for x in half_extents],
            'mass_kg': round(mass_kg, 3),
            'lo': [round(float(x), 5) for x in lo],
            'hi': [round(float(x), 5) for x in hi],
        })

    # Also mark non-leaf door hardware and decorative leaf trim panels as consumed so they never pin the leaf
    for idx, p in enumerate(parts):
        obj = str(p.get('object') or '')
        if obj.startswith(('door_hinge_', 'door_leaf_hinge_', 'door_handle__', 'door_leaf_detail__')):
            consumed_indices.add(idx)

    return doors, consumed_indices


def _yaw_to_wxyz(yaw_rad: float) -> tuple[float, float, float, float]:
    half = 0.5 * float(yaw_rad)
    return (math.cos(half), 0.0, 0.0, math.sin(half))


def export_sim_package(
    export_dir: Path,
    out_dir: Path,
    *,
    manifest_path: Path | None = None,
    write_usd: bool = True,
    write_mjcf: bool = True,
    with_clutter: bool = False,
    clutter_seed: int = 0,
    clutter_max_per_surface: int = 5,
    deformable_cloth: bool = False,
    deformable_softbody: bool = False,
    with_curtains: bool = False,
) -> dict[str, Any]:
    """Build unified OpenUSD (UsdPhysics), MuJoCo XML, and sim_manifest.json from a RoboHome export."""
    E = load_export_json(export_dir)
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8')) if manifest_path and Path(manifest_path).is_file() else {}
    rooms = normalize_rooms(manifest)
    out_dir.mkdir(parents=True, exist_ok=True)
    parts = E.get('parts', [])
    bin_archive = load_binary_mesh_archive(export_dir, parts, auto_build_cache=True, cache_dir=out_dir)

    # 1. Extract genuine segmented movable doors first
    real_doors, consumed_door_parts = _extract_real_doors(parts, export_dir, bin_archive)

    # 2. Group remaining parts: keep architecture per-part (preserves floor slabs & wall doorways)
    arch_colliders: list[dict[str, Any]] = []
    by_ent: dict[str, list[dict[str, Any]]] = {}
    for idx, p in enumerate(parts):
        if idx in consumed_door_parts:
            continue
        cols = set(p.get('collections') or [])
        if '07_Ceiling_TopPlate' in cols:
            continue
        obj = str(p.get('object') or '')
        is_arch = bool(cols & ARCH_COLLECTIONS) or obj.startswith('door_frame__')
        if is_arch:
            # Skip thin window glass panes from solid wall collision; keep frames/walls/floors
            if '06_Windows' in cols and (
                float((p.get('material') or {}).get('transmission', 0.0)) > 0.5
                or 'glass' in obj.lower()
            ):
                continue
            V, _, _, _ = read_part_mesh(export_dir, p, bin_archive=bin_archive)
            if len(V) == 0:
                continue
            lo = V.min(axis=0).astype(np.float64)
            hi = V.max(axis=0).astype(np.float64)
            if np.all((hi - lo) < 1e-4):
                continue
            center = 0.5 * (lo + hi)
            hs = np.maximum(0.5 * (hi - lo), 0.005)
            kind = 'floor' if '01_Floors' in cols else ('wall' if '02_Walls_Lower' in cols else 'frame')
            arch_colliders.append({
                'name': _safe_name(f'arch_{kind}_{idx:04d}_{obj[:24]}'),
                'kind': kind,
                'object': obj,
                'center': [round(float(x), 5) for x in center],
                'half_extents': [round(float(x), 5) for x in hs],
                'yaw_rad': 0.0,
                'lo': [round(float(x), 5) for x in (center - hs)],
                'hi': [round(float(x), 5) for x in (center + hs)],
            })
            continue
        eid = str(p.get('entity') or obj or f'part_{idx}')
        by_ent.setdefault(eid, []).append(p)

    ent_cat_map: dict[str, tuple[str, str]] = {}
    for row in manifest.get('entities', []):
        if isinstance(row, dict) and row.get('entity_id'):
            ent_cat_map[str(row['entity_id'])] = (str(row.get('category', '')), str(row.get('room_id', '')))

    entities_out: list[dict[str, Any]] = []
    entity_geometry: dict[str, tuple[np.ndarray, np.ndarray | None]] = {}
    articulation_hints: list[dict[str, Any]] = []
    furniture_collider_count = 0

    for eid, plist in sorted(by_ent.items()):
        cat, room_id = ent_cat_map.get(eid, (str(plist[0].get('object', '')), ''))
        all_v: list[np.ndarray] = []
        all_f: list[np.ndarray] = []
        v_offset = 0
        for p in plist:
            V, _, _, F = read_part_mesh(export_dir, p, bin_archive=bin_archive)
            if len(V) > 0:
                all_v.append(V)
                if F is not None and len(F) > 0:
                    all_f.append(np.asarray(F, dtype=np.int64) + v_offset)
                v_offset += len(V)
        if not all_v:
            continue
        verts = np.vstack(all_v)
        faces = np.vstack(all_f) if all_f else None
        lo, hi = verts.min(0), verts.max(0)
        boxes = decompose_furniture_boxes(verts, cat or eid, faces=faces)
        furniture_collider_count += len(boxes)
        ent_rec = {
            'entity_id': eid,
            'category': cat,
            'room_id': room_id,
            'is_arch': False,
            'lo': [round(float(x), 4) for x in lo],
            'hi': [round(float(x), 4) for x in hi],
            'colliders': boxes,
            'part_files': [p.get('file') or p.get('bin_key') for p in plist],
        }
        entities_out.append(ent_rec)
        entity_geometry[eid] = (verts, faces)
        hint = build_articulation_hint(ent_rec)
        if hint is not None:
            articulation_hints.append(hint)

    surfaces, rois = extract_support_surfaces_and_rois(entities_out, entity_geometry=entity_geometry)

    # Optionally generate clutter and inject into USD/MJCF below
    clutter_items: list[dict[str, Any]] = []
    if with_clutter:
        from populate_clutter import populate_support_surfaces

        clutter_items = populate_support_surfaces(
            surfaces,
            scene_entities=entities_out,
            arch_colliders=arch_colliders,
            seed=clutter_seed,
            max_per_surface=clutter_max_per_surface,
        )

    total_colliders = len(arch_colliders) + furniture_collider_count + len(real_doors)

    usd_written = None
    if write_usd:
        try:
            from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics
        except ImportError as exc:
            raise RuntimeError(
                'OpenUSD (pxr) is required when write_usd=True; install usd-core or pass --no-usd'
            ) from exc

        usd_path = out_dir / 'scene_physics.usdc'
        st = Usd.Stage.CreateNew(str(usd_path))
        UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(st, 1.0)
        world = UsdGeom.Xform.Define(st, '/World')
        st.SetDefaultPrim(world.GetPrim())
        scene = UsdPhysics.Scene.Define(st, '/World/PhysicsScene')
        scene.CreateGravityDirectionAttr().Set(Gf.Vec3f(0.0, 0.0, -1.0))
        scene.CreateGravityMagnitudeAttr().Set(9.81)
        UsdGeom.Xform.Define(st, '/World/Architecture')
        UsdGeom.Xform.Define(st, '/World/Colliders')
        UsdGeom.Xform.Define(st, '/World/Articulations')

        # Architecture static colliders (floors, walls, window/door frames)
        for aidx, abox in enumerate(arch_colliders):
            c = abox['center']
            size = [2.0 * h for h in abox['half_extents']]
            cube = UsdGeom.Cube.Define(st, f"/World/Architecture/{abox['name']}_{aidx:04d}")
            cube.CreateSizeAttr(1.0)
            xf = UsdGeom.Xformable(cube)
            xf.AddTranslateOp().Set(Gf.Vec3d(float(c[0]), float(c[1]), float(c[2])))
            xf.AddScaleOp().Set(Gf.Vec3f(float(size[0]), float(size[1]), float(size[2])))
            UsdPhysics.CollisionAPI.Apply(cube.GetPrim())

        # Furniture oriented multi-part static colliders
        for idx, ent in enumerate(entities_out):
            safe = _safe_name(ent['entity_id'])
            epath = f'/World/Colliders/{safe}_{idx:03d}'
            UsdGeom.Xform.Define(st, epath)
            for cidx, box in enumerate(ent['colliders']):
                c = box['center']
                size = [2.0 * h for h in box['half_extents']]
                yaw_deg = math.degrees(float(box.get('yaw_rad', 0.0)))
                cube = UsdGeom.Cube.Define(st, f'{epath}/c{cidx:02d}')
                cube.CreateSizeAttr(1.0)
                xf = UsdGeom.Xformable(cube)
                xf.AddTranslateOp().Set(Gf.Vec3d(float(c[0]), float(c[1]), float(c[2])))
                if abs(yaw_deg) > 1e-4:
                    xf.AddRotateZOp().Set(float(yaw_deg))
                xf.AddScaleOp().Set(Gf.Vec3f(float(size[0]), float(size[1]), float(size[2])))
                UsdPhysics.CollisionAPI.Apply(cube.GetPrim())

        # Genuine articulated movable doors (valid RigidBodyAPI + ArticulationRootAPI + body0/body1 + DriveAPI)
        for didx, door in enumerate(real_doors):
            safe_d = _safe_name(door['door_id'])
            root_path = f'/World/Articulations/{safe_d}_{didx:02d}'
            art_root = UsdGeom.Xform.Define(st, root_path)
            UsdPhysics.ArticulationRootAPI.Apply(art_root.GetPrim())

            # Static frame anchor prim (no RigidBodyAPI -> anchored to world)
            frame_path = f'{root_path}/frame'
            UsdGeom.Xform.Define(st, frame_path)

            # Movable door leaf rigid body
            leaf_path = f'{root_path}/leaf'
            leaf_xf = UsdGeom.Xform.Define(st, leaf_path)
            lc = door['leaf_center_xyz_m']
            lh = door['leaf_half_extents_m']
            UsdGeom.Xformable(leaf_xf).AddTranslateOp().Set(Gf.Vec3d(float(lc[0]), float(lc[1]), float(lc[2])))
            UsdPhysics.RigidBodyAPI.Apply(leaf_xf.GetPrim())
            mass_api = UsdPhysics.MassAPI.Apply(leaf_xf.GetPrim())
            mass_api.CreateMassAttr(float(door['mass_kg']))

            leaf_col = UsdGeom.Cube.Define(st, f'{leaf_path}/geom')
            leaf_col.CreateSizeAttr(1.0)
            UsdGeom.Xformable(leaf_col).AddScaleOp().Set(Gf.Vec3f(2.0 * lh[0], 2.0 * lh[1], 2.0 * lh[2]))
            UsdPhysics.CollisionAPI.Apply(leaf_col.GetPrim())

            # Handle affordance site attached to movable leaf
            handle_rel = [door['handle_xyz_m'][k] - lc[k] for k in range(3)]
            handle_xf = UsdGeom.Xform.Define(st, f'{leaf_path}/handle_site')
            UsdGeom.Xformable(handle_xf).AddTranslateOp().Set(Gf.Vec3d(*handle_rel))

            # Revolute joint binding frame (body0) -> leaf (body1) at exact hinge pivot
            hinge = door['anchor_xyz_m']
            hinge_rel_leaf = [hinge[k] - lc[k] for k in range(3)]
            j = UsdPhysics.RevoluteJoint.Define(st, f'{root_path}/hinge_joint')
            j.CreateBody0Rel().SetTargets([Sdf.Path(frame_path)])
            j.CreateBody1Rel().SetTargets([Sdf.Path(leaf_path)])
            j.CreateAxisAttr(door['axis'])
            j.CreateLowerLimitAttr(float(door['limits_deg'][0]))
            j.CreateUpperLimitAttr(float(door['limits_deg'][1]))
            j.CreateLocalPos0Attr().Set(Gf.Vec3f(float(hinge[0]), float(hinge[1]), float(hinge[2])))
            j.CreateLocalPos1Attr().Set(Gf.Vec3f(float(hinge_rel_leaf[0]), float(hinge_rel_leaf[1]), float(hinge_rel_leaf[2])))
            j.CreateLocalRot0Attr().Set(Gf.Quatf(1.0, 0.0, 0.0, 0.0))
            j.CreateLocalRot1Attr().Set(Gf.Quatf(1.0, 0.0, 0.0, 0.0))
            j.CreateJointEnabledAttr(True)
            drive = UsdPhysics.DriveAPI.Apply(j.GetPrim(), 'angular')
            drive.CreateTypeAttr('force')
            drive.CreateDampingAttr(2.0)
            drive.CreateStiffnessAttr(0.0)

        st.GetRootLayer().Save()
        del st
        if clutter_items:
            from populate_clutter import inject_clutter_into_usd
            inject_clutter_into_usd(usd_path, clutter_items)
        usd_written = str(usd_path)

    mjcf_written = None
    if write_mjcf:
        use_implicit = bool(deformable_cloth or deformable_softbody or with_curtains)
        opt_int = ' integrator="implicitfast"' if use_implicit else ''
        mjcf_lines = [
            '<mujoco model="robohome_sim">',
            '  <compiler angle="radian" autolimits="true"/>',
            f'  <option timestep="0.002"{opt_int} noslip_iterations="10" impratio="5"/>',
            '  <worldbody>',
        ]
        # Architecture static colliders (floors, walls, window/door frames)
        for aidx, abox in enumerate(arch_colliders):
            c = abox['center']
            hs = abox['half_extents']
            rgba = '0.82 0.78 0.72 1' if abox['kind'] == 'floor' else '0.88 0.88 0.86 1'
            mjcf_lines.append(
                f'    <geom name="{abox["name"]}_{aidx:04d}" type="box" '
                f'pos="{c[0]:.5f} {c[1]:.5f} {c[2]:.5f}" '
                f'size="{hs[0]:.5f} {hs[1]:.5f} {hs[2]:.5f}" '
                f'rgba="{rgba}" contype="1" conaffinity="1"/>'
            )

        # Furniture oriented multi-part colliders
        for idx, ent in enumerate(entities_out):
            safe = _safe_name(ent['entity_id'])
            for cidx, box in enumerate(ent['colliders']):
                c = box['center']
                hs = box['half_extents']
                qw, qx, qy, qz = _yaw_to_wxyz(float(box.get('yaw_rad', 0.0)))
                mjcf_lines.append(
                    f'    <geom name="col_{safe}_{idx:03d}_{cidx:02d}" type="box" '
                    f'pos="{c[0]:.5f} {c[1]:.5f} {c[2]:.5f}" '
                    f'quat="{qw:.5f} {qx:.5f} {qy:.5f} {qz:.5f}" '
                    f'size="{hs[0]:.5f} {hs[1]:.5f} {hs[2]:.5f}" '
                    f'rgba="0.62 0.56 0.48 1" contype="1" conaffinity="1"/>'
                )

        # Genuine articulated movable doors (real <body> + <joint type="hinge"/>)
        for didx, door in enumerate(real_doors):
            safe_d = _safe_name(door['door_id'])
            h = door['anchor_xyz_m']
            lc = door['leaf_center_xyz_m']
            lh = door['leaf_half_extents_m']
            rel_c = [lc[k] - h[k] for k in range(3)]
            rel_hdl = [door['handle_xyz_m'][k] - h[k] for k in range(3)]
            lo_r, hi_r = door['limits_rad']
            mjcf_lines.append(f'    <body name="door_{safe_d}_{didx:02d}" pos="{h[0]:.5f} {h[1]:.5f} {h[2]:.5f}">')
            mjcf_lines.append(
                f'      <joint name="{safe_d}_{didx:02d}_hinge" type="hinge" axis="0 0 1" '
                f'pos="0 0 0" limited="true" range="{lo_r:.5f} {hi_r:.5f}" damping="2.0"/>'
            )
            mjcf_lines.append(
                f'      <geom name="door_leaf_{safe_d}_{didx:02d}" type="box" '
                f'pos="{rel_c[0]:.5f} {rel_c[1]:.5f} {rel_c[2]:.5f}" '
                f'size="{lh[0]:.5f} {lh[1]:.5f} {lh[2]:.5f}" '
                f'mass="{door["mass_kg"]:.3f}" rgba="0.48 0.32 0.20 1" contype="1" conaffinity="1"/>'
            )
            mjcf_lines.append(
                f'      <site name="handle_{safe_d}_{didx:02d}" '
                f'pos="{rel_hdl[0]:.5f} {rel_hdl[1]:.5f} {rel_hdl[2]:.5f}" size="0.025"/>'
            )
            mjcf_lines.append('    </body>')

        # Optional MuJoCo 3.x <flexcomp> deformable tetrahedral soft-body pillows on bed ROIs
        n_softbodies = 0
        if deformable_softbody:
            ent_by_id = {e['entity_id']: e for e in entities_out}
            for ridx, roi in enumerate(rois):
                if roi.get('multiphysics_kind') != 'cloth_bedding':
                    continue
                bmin = roi['bounds_min']
                bmax = roi['bounds_max']
                cx = 0.5 * (float(bmin[0]) + float(bmax[0]))
                cy = 0.5 * (float(bmin[1]) + float(bmax[1]))
                # Spawn pillow cleanly above the highest collider top of the bed to guarantee zero initial penetration
                ent_ref = ent_by_id.get(roi.get('entity_id', ''))
                if ent_ref and ent_ref.get('colliders'):
                    top_z = max(float(b['center'][2]) + float(b['half_extents'][2]) for b in ent_ref['colliders'])
                else:
                    top_z = float(bmax[2])
                z_bed = top_z + 0.08
                mjcf_lines.append(
                    f'    <flexcomp name="soft_pillow_{ridx:02d}" type="box" count="3 3 2" '
                    f'spacing="0.16 0.12 0.05" pos="{cx:.5f} {cy:.5f} {z_bed:.5f}" '
                    f'dim="3" mass="0.65" radius="0.015" rgba="0.92 0.90 0.86 1">'
                )
                mjcf_lines.append('      <contact condim="3" selfcollide="none" solref="0.02 1.0" friction="0.8 0.005 0.0001"/>')
                mjcf_lines.append('      <edge damping="0.005"/>')
                mjcf_lines.append('      <elasticity young="250" poisson="0.30" damping="0.0005"/>')
                mjcf_lines.append('    </flexcomp>')
                n_softbodies += 1

        # Optional MuJoCo 3.x <flexcomp> pinned-top hanging cloth curtains on living/bedroom windows
        curtain_records: list[dict[str, Any]] = []
        if with_curtains:
            fp = manifest.get('floor_plan') or {}
            wall_t = float(fp.get('wall_thickness_m', 0.20))
            skip_w = {'kitchen', 'bathroom', 'bath', 'toilet', 'laundry', 'balcony', 'storage'}
            for widx, win in enumerate(fp.get('windows') or []):
                rtype = str(win.get('room_type') or win.get('room_id') or '').lower()
                if any(st in rtype for st in skip_w):
                    continue
                ori = str(win.get('wall_orientation', '')).upper()
                side = str(win.get('side', '')).upper()
                iv = win.get('window_interval_m')
                if ori not in ('H', 'V') or not iv or len(iv) != 2:
                    continue
                lo_m, hi_m = float(iv[0]), float(iv[1])
                win_w = abs(hi_m - lo_m)
                if win_w < 0.45:
                    continue
                mid_m = 0.5 * (lo_m + hi_m)
                w_line = float(win.get('wall_line_m', 0.0))
                sill_h = float(win.get('sill_height_m', 0.90))
                head_h = float(win.get('head_height_m', 2.40))
                if ori == 'H':
                    inw = 1.0 if side == 'S' else -1.0
                    px, py = mid_m, w_line + inw * (0.5 * wall_t + 0.12)
                    yaw = 0.0 if inw > 0 else math.pi
                else:
                    inw = 1.0 if side == 'W' else -1.0
                    px, py = w_line + inw * (0.5 * wall_t + 0.12), mid_m
                    yaw = -0.5 * math.pi if inw > 0 else 0.5 * math.pi
                curt_h = max(0.80, head_h - sill_h + 0.15)
                panel_w = max(0.32, min(0.55, win_w * 0.28))
                curtain_records.append({
                    'window_id': str(win.get('window_id', f'win_{widx}')),
                    'room_id': str(win.get('room_id', '')),
                    'pos_m': [round(px, 4), round(py, 4), round(sill_h, 4)],
                    'yaw_rad': round(yaw, 5),
                    'window_width_m': round(win_w, 4),
                    'panel_width_m': round(panel_w, 4),
                    'height_m': round(curt_h, 4),
                    'deformable': True,
                })
                nx_c, nz_c = 5, 7
                dx_c = panel_w / max(1, nx_c - 1)
                dz_c = curt_h / max(1, nz_c - 1)
                qw_c, qx_c, qy_c, qz_c = _yaw_to_wxyz(yaw)
                # Pin top row vertices (k = nz_c - 1) to rod height; flexcomp grid lies in local XY so rotate X +90 deg
                # Local X stays width, local Y maps to +Z height -> combined quat = Rz(yaw) * Rx(pi/2)
                ch, sh = math.cos(0.5 * yaw), math.sin(0.5 * yaw)
                s45 = math.sqrt(0.5)
                qw = ch * s45
                qx = ch * s45
                qy = sh * s45
                qz = sh * s45
                pin_ids = ' '.join(str((nz_c - 1) * nx_c + ix) for ix in range(nx_c))
                mjcf_lines.append(
                    f'    <flexcomp name="curtain_cloth_{widx:02d}" type="grid" count="{nx_c} {nz_c} 1" '
                    f'spacing="{dx_c:.4f} {dz_c:.4f} 0.020" '
                    f'pos="{px:.5f} {py:.5f} {sill_h + 0.5 * curt_h:.5f}" '
                    f'quat="{qw:.5f} {qx:.5f} {qy:.5f} {qz:.5f}" '
                    f'dim="2" mass="0.80" radius="0.006" rgba="0.84 0.81 0.76 1">'
                )
                mjcf_lines.append(f'      <pin id="{pin_ids}"/>')
                mjcf_lines.append('      <contact condim="3" selfcollide="none" solref="0.02 1.0" friction="0.85 0.005 0.0001"/>')
                mjcf_lines.append('      <edge damping="0.005"/>')
                mjcf_lines.append('      <elasticity young="50" poisson="0.25" damping="0.0005"/>')
                mjcf_lines.append('    </flexcomp>')

        mjcf_lines.append('  </worldbody>')
        mjcf_lines.append('</mujoco>')
        mjcf_path = out_dir / 'home_sim.xml'
        mjcf_path.write_text('\n'.join(mjcf_lines) + '\n', encoding='utf-8')
        if clutter_items:
            from populate_clutter import inject_clutter_into_mjcf
            inject_clutter_into_mjcf(mjcf_path, clutter_items, deformable_cloth=deformable_cloth)
        mjcf_written = str(mjcf_path)
    else:
        n_softbodies = 0
        curtain_records = []

    sim_manifest = {
        'schema': 'robohome.sim_package.v3',
        'n_rooms': len(rooms),
        'n_arch_colliders': len(arch_colliders),
        'n_floor_colliders': sum(1 for a in arch_colliders if a['kind'] == 'floor'),
        'n_wall_colliders': sum(1 for a in arch_colliders if a['kind'] == 'wall'),
        'n_entities': len(entities_out),
        'n_decomposed_colliders': total_colliders,
        'n_articulations': len(real_doors),
        'n_articulation_hints': len(articulation_hints),
        'n_support_surfaces': len(surfaces),
        'n_multiphysics_rois': len(rois),
        'n_clutter_objects': len(clutter_items),
        'n_curtains': len(curtain_records),
        'n_softbodies': n_softbodies,
        'deformable_cloth': bool(deformable_cloth),
        'deformable_softbody': bool(deformable_softbody),
        'usd_physics': usd_written,
        'mjcf': mjcf_written,
        'articulations': real_doors,
        'articulation_hints': articulation_hints,
        'support_surfaces': surfaces,
        'multiphysics_rois': rois,
        'arch_colliders': arch_colliders,
        'entities': entities_out,
        'clutter_objects': clutter_items,
        'curtains': curtain_records,
    }
    (out_dir / 'sim_manifest.json').write_text(json.dumps(sim_manifest, indent=2) + '\n', encoding='utf-8')
    return sim_manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--export', required=True, type=Path, help='export_pbr_scene.py output directory')
    ap.add_argument('--manifest', type=Path, default=None, help='composition_manifest.runtime.json or home.json')
    ap.add_argument('--out', required=True, type=Path, help='output simulation package directory')
    ap.add_argument('--no-usd', action='store_true', help='skip OpenUSD UsdPhysics generation')
    ap.add_argument('--no-mjcf', action='store_true', help='skip MuJoCo XML generation')
    ap.add_argument('--with-clutter', action='store_true', help='also populate & inject dynamic clutter objects into USD/MJCF')
    ap.add_argument('--clutter-seed', type=int, default=0)
    ap.add_argument('--clutter-max-per-surface', type=int, default=5)
    ap.add_argument('--deformable-cloth', action='store_true', help='export deformable cloth clutter as MuJoCo <flexcomp dim=2> grids')
    ap.add_argument('--deformable-softbody', action='store_true', help='export soft-body bed pillows as MuJoCo <flexcomp dim=3> tetrahedra')
    ap.add_argument('--with-curtains', action='store_true', help='export pinned-top hanging cloth curtains into MJCF and sim_manifest.json')
    args = ap.parse_args(argv)
    summary = export_sim_package(
        args.export,
        args.out,
        manifest_path=args.manifest,
        write_usd=not args.no_usd,
        write_mjcf=not args.no_mjcf,
        with_clutter=args.with_clutter,
        clutter_seed=args.clutter_seed,
        clutter_max_per_surface=args.clutter_max_per_surface,
        deformable_cloth=args.deformable_cloth,
        deformable_softbody=args.deformable_softbody,
        with_curtains=args.with_curtains,
    )
    skip_keys = {'entities', 'arch_colliders', 'articulations', 'articulation_hints', 'support_surfaces', 'multiphysics_rois', 'clutter_objects', 'curtains'}
    print(json.dumps({k: v for k, v in summary.items() if k not in skip_keys}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
