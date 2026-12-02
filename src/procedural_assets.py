"""Parametric procedural 3D household asset & PBR texture factory for RoboHome.

Inspired by Gym-Anything's co-authored procedural geometry + custom MDL approach:
  - Axisymmetric vessels (mugs, crystal cups, wine/water bottles, bowls, plates, pen holders)
    are generated as exact solids of revolution with real inner/outer wall thickness so OVRTX
    dielectric shaders refract through physical glass walls with Beer-Lambert volume absorption.
  - Compound props (hardcover books, tissue boxes with protruding tissue, remotes with tactile
    button arrays, apples with stems, folded woven towels/napkins) combine beveled geometry,
    swept tubes, and deterministic procedural PBR textures (albedo + tangent-space normal +
    roughness + printed labels/covers) with zero external network dependencies.
  - Every generated asset sits flush on z = 0.0 in its local frame and exports cleanly to
    OpenUSD (with custom MDL shaders), Wavefront OBJ, and MuJoCo MJCF.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import shutil
from typing import Any

import numpy as np

MDL_DIR = Path(__file__).resolve().parent / 'assets' / 'mdl'

SUPPORTED_CATEGORIES = (
    'mug',
    'cup',
    'wine_glass',
    'bottle',
    'wine_bottle',
    'bowl',
    'plate',
    'apple',
    'book',
    'notebook',
    'tissue_box',
    'remote',
    'pen_holder',
    'napkin',
    'kitchen_towel',
    'curtain',
)


@dataclass
class SubMesh:
    """Single material-homogeneous mesh component of a procedural asset."""

    name: str
    vertices: np.ndarray  # (N, 3) float32
    normals: np.ndarray   # (N, 3) float32
    uvs: np.ndarray       # (N, 2) float32
    faces: np.ndarray     # (M, 3) int32
    material: dict[str, Any]


@dataclass
class ProceduralAsset:
    """Complete procedural household asset with visual submeshes, textures, and physics specs."""

    category: str
    seed: int
    submeshes: list[SubMesh]
    mass_kg: float
    friction: float
    deformable: bool = False
    textures: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        all_v = np.vstack([sm.vertices for sm in self.submeshes if len(sm.vertices) > 0])
        return all_v.min(axis=0).astype(np.float64), all_v.max(axis=0).astype(np.float64)


# ---------------------------------------------------------------------------
# Geometry builders (watertight, outward CCW normals, clean UVs, z_min = 0)
# ---------------------------------------------------------------------------

def _compute_smooth_normals(verts: np.ndarray, faces: np.ndarray) -> np.ndarray:
    v = np.asarray(verts, dtype=np.float64)
    f = np.asarray(faces, dtype=np.int64)
    n = np.zeros_like(v)
    if len(f) == 0:
        return np.zeros((len(v), 3), dtype=np.float32)
    v0, v1, v2 = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    np.add.at(n, f[:, 0], fn)
    np.add.at(n, f[:, 1], fn)
    np.add.at(n, f[:, 2], fn)
    lens = np.linalg.norm(n, axis=1, keepdims=True)
    deg = (lens[:, 0] < 1e-12)
    n = np.divide(n, np.maximum(lens, 1e-12))
    if np.any(deg):
        n[deg] = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    return n.astype(np.float32)


def signed_mesh_volume(verts: np.ndarray, faces: np.ndarray) -> float:
    """Signed volume of a closed triangle mesh (>0 confirms outward CCW normals)."""
    v = np.asarray(verts, dtype=np.float64)
    f = np.asarray(faces, dtype=np.int64)
    if len(f) == 0:
        return 0.0
    v0, v1, v2 = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    return float(np.sum(np.einsum('ij,ij->i', v0, np.cross(v1, v2))) / 6.0)


def revolve_profile(
    rz_profile: list[tuple[float, float]],
    *,
    sections: int = 48,
    crease_deg: float = 42.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Revolve a closed (r, z) polygon CCW around +Z with crease-aware outward normals and UVs.

    Points should trace outward-facing boundary CCW in the (r, z) half-plane (e.g. bottom center
    outward -> outer wall upward -> rim inward -> inner wall downward -> inner floor to axis).
    """
    pts = [(max(0.0, float(r)), float(z)) for r, z in rz_profile]
    if len(pts) < 3:
        raise ValueError('rz_profile needs at least 3 points')
    # Close loop if open
    if abs(pts[0][0] - pts[-1][0]) > 1e-7 or abs(pts[0][1] - pts[-1][1]) > 1e-7:
        pts.append(pts[0])

    # Compute per-segment outward 2D normals (dz, -dr) and arc-length V coordinates
    segs: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float], float, float]] = []
    arc_len = 0.0
    for i in range(len(pts) - 1):
        r0, z0 = pts[i]
        r1, z1 = pts[i + 1]
        dr, dz = r1 - r0, z1 - z0
        seg_l = math.hypot(dr, dz)
        if seg_l < 1e-7:
            continue
        nr, nz = dz / seg_l, -dr / seg_l
        segs.append(((r0, z0), (r1, z1), (nr, nz), arc_len, arc_len + seg_l))
        arc_len += seg_l

    total_len = max(arc_len, 1e-6)
    cos_crease = math.cos(math.radians(crease_deg))

    # Build smooth chains split at sharp creases
    n_seg = len(segs)
    verts_list: list[list[float]] = []
    norms_list: list[list[float]] = []
    uvs_list: list[list[float]] = []
    faces_list: list[list[int]] = []

    thetas = np.linspace(0.0, 2.0 * math.pi, sections + 1)
    cos_t = np.cos(thetas)
    sin_t = np.sin(thetas)

    def _vertex_normal(seg_idx: int, at_end: bool) -> tuple[float, float]:
        nr, nz = segs[seg_idx][2]
        adj_idx = (seg_idx + 1) % n_seg if at_end else (seg_idx - 1) % n_seg
        anr, anz = segs[adj_idx][2]
        if (nr * anr + nz * anz) >= cos_crease:
            sr, sz = nr + anr, nz + anz
            sl = math.hypot(sr, sz)
            if sl > 1e-8:
                return sr / sl, sz / sl
        return nr, nz

    for si, ((r0, z0), (r1, z1), _sn, s0, s1) in enumerate(segs):
        nr0, nz0 = _vertex_normal(si, at_end=False)
        nr1, nz1 = _vertex_normal(si, at_end=True)
        v0_uv = s0 / total_len
        v1_uv = s1 / total_len

        base = len(verts_list)
        for j in range(sections + 1):
            u = j / sections
            ct, st = float(cos_t[j]), float(sin_t[j])
            verts_list.append([r0 * ct, r0 * st, z0])
            norms_list.append([nr0 * ct, nr0 * st, nz0])
            uvs_list.append([u, v0_uv])
        row1 = len(verts_list)
        for j in range(sections + 1):
            u = j / sections
            ct, st = float(cos_t[j]), float(sin_t[j])
            verts_list.append([r1 * ct, r1 * st, z1])
            norms_list.append([nr1 * ct, nr1 * st, nz1])
            uvs_list.append([u, v1_uv])

        for j in range(sections):
            a = base + j
            b = base + j + 1
            c = row1 + j + 1
            d = row1 + j
            if r0 > 1e-6:
                faces_list.append([a, b, c])
            if r1 > 1e-6:
                faces_list.append([a, c, d])

    V = np.asarray(verts_list, dtype=np.float32)
    N = np.asarray(norms_list, dtype=np.float32)
    lens = np.linalg.norm(N, axis=1, keepdims=True)
    N = np.divide(N, np.maximum(lens, 1e-8)).astype(np.float32)
    UV = np.asarray(uvs_list, dtype=np.float32)
    F = np.asarray(faces_list, dtype=np.int32)
    return V, N, UV, F


def sweep_tube(
    curve_pts: np.ndarray,
    radius: float | np.ndarray,
    *,
    radial_sections: int = 16,
    cap_ends: bool = True,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Sweep a smooth circular cross-section along a 3D polyline using parallel-transport frames."""
    pts = np.asarray(curve_pts, dtype=np.float64)
    M = len(pts)
    if M < 2:
        raise ValueError('curve_pts requires at least 2 points')
    if np.ndim(radius) == 0:
        radii = np.full(M, float(radius), dtype=np.float64)
    else:
        radii = np.asarray(radius, dtype=np.float64)

    tangents = np.zeros_like(pts)
    tangents[0] = pts[1] - pts[0]
    tangents[-1] = pts[-1] - pts[-2]
    if M > 2:
        tangents[1:-1] = pts[2:] - pts[:-2]
    tangents /= np.maximum(np.linalg.norm(tangents, axis=1, keepdims=True), 1e-9)

    ref = np.array([0.0, 0.0, 1.0]) if abs(tangents[0, 2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    n_vec = np.cross(tangents[0], ref)
    n_vec /= max(np.linalg.norm(n_vec), 1e-9)
    normals_frame = [n_vec]
    for i in range(1, M):
        t_prev, t_cur = tangents[i - 1], tangents[i]
        axis = np.cross(t_prev, t_cur)
        ax_len = np.linalg.norm(axis)
        nv = normals_frame[-1].copy()
        if ax_len > 1e-8:
            axis /= ax_len
            ang = math.acos(float(np.clip(np.dot(t_prev, t_cur), -1.0, 1.0)))
            c_a, s_a = math.cos(ang), math.sin(ang)
            nv = nv * c_a + np.cross(axis, nv) * s_a + axis * np.dot(axis, nv) * (1.0 - c_a)
        nv -= t_cur * np.dot(nv, t_cur)
        nv /= max(np.linalg.norm(nv), 1e-9)
        normals_frame.append(nv)

    thetas = np.linspace(0.0, 2.0 * math.pi, radial_sections + 1)
    verts, norms, uvs, faces = [], [], [], []
    for i in range(M):
        t_cur = tangents[i]
        nv = normals_frame[i]
        bv = np.cross(t_cur, nv)
        v_coord = i / max(1, M - 1)
        for j in range(radial_sections + 1):
            ang = float(thetas[j])
            d_out = math.cos(ang) * nv + math.sin(ang) * bv
            verts.append(pts[i] + radii[i] * d_out)
            norms.append(d_out)
            uvs.append([j / radial_sections, v_coord])

    stride = radial_sections + 1
    for i in range(M - 1):
        for j in range(radial_sections):
            a = i * stride + j
            b = a + 1
            c = (i + 1) * stride + j + 1
            d = (i + 1) * stride + j
            faces.append([a, b, c])
            faces.append([a, c, d])

    if cap_ends:
        # Start cap (outward = -tangents[0])
        c0 = len(verts)
        verts.append(pts[0])
        norms.append(-tangents[0])
        uvs.append([0.5, 0.0])
        for j in range(radial_sections):
            faces.append([c0, j + 1, j])
        # End cap (outward = +tangents[-1])
        c1 = len(verts)
        verts.append(pts[-1])
        norms.append(tangents[-1])
        uvs.append([0.5, 1.0])
        base = (M - 1) * stride
        for j in range(radial_sections):
            faces.append([c1, base + j, base + j + 1])

    return (
        np.asarray(verts, dtype=np.float32),
        np.asarray(norms, dtype=np.float32),
        np.asarray(uvs, dtype=np.float32),
        np.asarray(faces, dtype=np.int32),
    )


def beveled_box(
    sx: float,
    sy: float,
    sz: float,
    *,
    bevel: float = 0.004,
    center_xy: tuple[float, float] = (0.0, 0.0),
    z_base: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Generate a chamfered/beveled box with clean box-projected UVs resting at z_base."""
    hx, hy, hz = 0.5 * sx, 0.5 * sy, 0.5 * sz
    b = min(float(bevel), 0.25 * min(sx, sy, sz))
    # Construct unit sphere-projected 3x3x3 subdivided cube mapped onto beveled box coordinates
    # Cleaner & exact: 6-face grid (4x4 per face) clamped into superellipsoid/bevel shape
    n = 4
    grid = np.linspace(-1.0, 1.0, n)
    # Build per-face smooth chamfered box using signed clamp toward inner core [hx-b, hy-b, hz-b]
    core = np.array([max(hx - b, 1e-5), max(hy - b, 1e-5), max(hz - b, 1e-5)], dtype=np.float64)
    face_defs = [
        (np.array([0, 0, 1.0]), np.array([1.0, 0, 0]), np.array([0, 1.0, 0])),   # +Z top
        (np.array([0, 0, -1.0]), np.array([1.0, 0, 0]), np.array([0, -1.0, 0])), # -Z bottom
        (np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), np.array([0, 0, 1.0])),   # +X
        (np.array([-1.0, 0, 0]), np.array([0, -1.0, 0]), np.array([0, 0, 1.0])), # -X
        (np.array([0, 1.0, 0]), np.array([-1.0, 0, 0]), np.array([0, 0, 1.0])),  # +Y
        (np.array([0, -1.0, 0]), np.array([1.0, 0, 0]), np.array([0, 0, 1.0])),  # -Y
    ]
    ext = np.array([hx, hy, hz], dtype=np.float64)
    verts, norms, uvs, faces = [], [], [], []

    for f_n, f_u, f_v in face_defs:
        base = len(verts)
        for iu, u in enumerate(grid):
            for iv, v in enumerate(grid):
                # Map [-1, 1] with concentrated points near bevel edges
                su = math.copysign(abs(u) ** 0.55, u)
                sv = math.copysign(abs(v) ** 0.55, v)
                raw = (f_n + su * f_u + sv * f_v) * ext
                clamped = np.clip(raw, -core, core)
                delta = raw - clamped
                dlen = np.linalg.norm(delta)
                if dlen > 1e-9:
                    nrm = delta / dlen
                    pos = clamped + b * nrm
                else:
                    nrm = f_n
                    pos = raw
                pos = pos + np.array([center_xy[0], center_xy[1], z_base + hz])
                verts.append(pos)
                norms.append(nrm)
                uvs.append([0.5 * (u + 1.0), 0.5 * (v + 1.0)])
        for iu in range(n - 1):
            for iv in range(n - 1):
                a = base + iu * n + iv
                b_i = base + (iu + 1) * n + iv
                c_i = base + (iu + 1) * n + (iv + 1)
                d_i = base + iu * n + (iv + 1)
                faces.append([a, b_i, c_i])
                faces.append([a, c_i, d_i])

    return (
        np.asarray(verts, dtype=np.float32),
        np.asarray(norms, dtype=np.float32),
        np.asarray(uvs, dtype=np.float32),
        np.asarray(faces, dtype=np.int32),
    )


def cylinder_wrap_mesh(
    radius: float,
    z0: float,
    z1: float,
    *,
    theta_span: float = 1.65 * math.pi,
    sections: int = 36,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Thin outward-facing cylindrical label sheet wrapped slightly outside a bottle wall."""
    thetas = np.linspace(-0.5 * theta_span, 0.5 * theta_span, sections + 1)
    verts, norms, uvs, faces = [], [], [], []
    for iz, (z, vc) in enumerate(((z0, 0.0), (z1, 1.0))):
        for j, th in enumerate(thetas):
            ct, st = math.cos(float(th)), math.sin(float(th))
            verts.append([radius * ct, radius * st, z])
            norms.append([ct, st, 0.0])
            uvs.append([j / sections, vc])
    stride = sections + 1
    for j in range(sections):
        a = j
        b = j + 1
        c = stride + j + 1
        d = stride + j
        faces.append([a, b, c])
        faces.append([a, c, d])
    return (
        np.asarray(verts, dtype=np.float32),
        np.asarray(norms, dtype=np.float32),
        np.asarray(uvs, dtype=np.float32),
        np.asarray(faces, dtype=np.int32),
    )


def folded_cloth_mesh(
    width: float,
    depth: float,
    *,
    thickness: float = 0.012,
    nx: int = 24,
    ny: int = 24,
    seed: int = 0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Folded cloth towel/napkin with soft pillowed fold profile and organic micro-wrinkles."""
    rng = np.random.default_rng(int(seed) + 73)
    xs = np.linspace(-0.5 * width, 0.5 * width, nx)
    ys = np.linspace(-0.5 * depth, 0.5 * depth, ny)
    gx, gy = np.meshgrid(xs, ys, indexing='ij')
    u = (gx / width) + 0.5
    v = (gy / depth) + 0.5

    # Soft rounded pillow profile at edges + gentle central fold ridge + subtle natural wave
    edge_x = np.sin(np.pi * np.clip(u, 0.0, 1.0)) ** 0.35
    edge_y = np.sin(np.pi * np.clip(v, 0.0, 1.0)) ** 0.35
    phase1 = float(rng.uniform(0.0, 2.0 * math.pi))
    phase2 = float(rng.uniform(0.0, 2.0 * math.pi))
    wrinkle = 0.0018 * np.sin(2.5 * np.pi * u + phase1) * np.cos(1.8 * np.pi * v + phase2)
    z_top = thickness * (0.25 + 0.75 * edge_x * edge_y) + wrinkle * edge_x * edge_y
    z_top = np.maximum(z_top, 0.0015)

    verts, uvs, faces = [], [], []
    # Top surface
    for i in range(nx):
        for j in range(ny):
            verts.append([gx[i, j], gy[i, j], z_top[i, j]])
            uvs.append([u[i, j], v[i, j]])
    # Bottom surface (z = 0.0005)
    bot_off = nx * ny
    for i in range(nx):
        for j in range(ny):
            verts.append([gx[i, j], gy[i, j], 0.0005])
            uvs.append([u[i, j], v[i, j]])

    for i in range(nx - 1):
        for j in range(ny - 1):
            a = i * ny + j
            b = (i + 1) * ny + j
            c = (i + 1) * ny + (j + 1)
            d = i * ny + (j + 1)
            faces.append([a, b, c])
            faces.append([a, c, d])
            # Bottom reversed
            ba, bb, bc, bd = bot_off + a, bot_off + b, bot_off + c, bot_off + d
            faces.append([ba, bc, bb])
            faces.append([ba, bd, bc])

    # Stitch outer perimeter skirt so cloth is a closed volume
    for i in range(nx - 1):
        # j = 0 edge
        t0, t1 = i * ny, (i + 1) * ny
        b0, b1 = bot_off + t0, bot_off + t1
        faces.append([t0, b0, b1])
        faces.append([t0, b1, t1])
        # j = ny - 1 edge
        t0, t1 = i * ny + (ny - 1), (i + 1) * ny + (ny - 1)
        b0, b1 = bot_off + t0, bot_off + t1
        faces.append([t0, b1, b0])
        faces.append([t0, t1, b1])
    for j in range(ny - 1):
        # i = 0 edge
        t0, t1 = j, j + 1
        b0, b1 = bot_off + t0, bot_off + t1
        faces.append([t0, b1, b0])
        faces.append([t0, t1, b1])
        # i = nx - 1 edge
        t0, t1 = (nx - 1) * ny + j, (nx - 1) * ny + j + 1
        b0, b1 = bot_off + t0, bot_off + t1
        faces.append([t0, b0, b1])
        faces.append([t0, b1, t1])

    V = np.asarray(verts, dtype=np.float32)
    UV = np.asarray(uvs, dtype=np.float32)
    F = np.asarray(faces, dtype=np.int32)
    N = _compute_smooth_normals(V, F)
    return V, N, UV, F


# ---------------------------------------------------------------------------
# Procedural PBR texture generators (zero internet required)
# ---------------------------------------------------------------------------

def generate_woven_fabric_maps(
    base_rgb: tuple[float, float, float] = (0.86, 0.84, 0.80),
    *,
    size: int = 256,
    weave_period: int = 8,
    seed: int = 0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Synthesize tileable woven cloth (albedo_rgb8, normal_gl_rgb8, roughness_rgb8)."""
    rng = np.random.default_rng(int(seed) + 19)
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    p = float(weave_period)
    cell_x = np.floor(x / p).astype(np.int32)
    cell_y = np.floor(y / p).astype(np.int32)
    fx = (x % p) / p
    fy = (y % p) / p
    parity = (cell_x + cell_y) & 1

    warp = np.sin(np.pi * fx) ** 0.7 * (0.65 + 0.35 * np.sin(np.pi * fy))
    weft = np.sin(np.pi * fy) ** 0.7 * (0.65 + 0.35 * np.sin(np.pi * fx))
    micro_noise = rng.normal(0.0, 0.035, size=(size, size)).astype(np.float32)
    height = np.where(parity == 0, warp, weft) + micro_noise

    # Albedo with subtle weave shadow + yarn variation
    shade = np.clip(0.84 + 0.22 * height, 0.65, 1.08)
    base = np.asarray(base_rgb, dtype=np.float32)[None, None, :]
    albedo = np.clip(base * shade[..., None] * 255.0, 0.0, 255.0).astype(np.uint8)

    # OpenGL tangent-space normal map from finite differences
    gx = np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)
    gy = np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)
    strength = 2.4
    nx_m = -gx * strength
    ny_m = gy * strength
    nz_m = np.ones_like(height)
    inv_l = 1.0 / np.sqrt(nx_m * nx_m + ny_m * ny_m + nz_m * nz_m)
    normal = np.stack([
        (0.5 * (nx_m * inv_l + 1.0)) * 255.0,
        (0.5 * (ny_m * inv_l + 1.0)) * 255.0,
        (0.5 * (nz_m * inv_l + 1.0)) * 255.0,
    ], axis=-1).clip(0, 255).astype(np.uint8)

    rough = np.clip((0.92 - 0.14 * height) * 255.0, 140.0, 248.0).astype(np.uint8)
    rough_rgb = np.repeat(rough[..., None], 3, axis=-1)
    return albedo, normal, rough_rgb


def _load_pil_font(size: int):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def generate_bottle_label_texture(
    *,
    brand: str = 'MAISON VALLEE',
    subtitle: str = 'RESERVE 2024',
    accent_rgb: tuple[int, int, int] = (128, 32, 36),
    seed: int = 0,
    size: tuple[int, int] = (512, 256),
) -> np.ndarray:
    """Render a crisp vintage paper bottle label with borders, crest, and bold readable typography."""
    w, h = size
    rng = np.random.default_rng(int(seed) + 31)
    paper = np.full((h, w, 3), [244, 238, 224], dtype=np.float32)
    paper += rng.normal(0.0, 2.5, size=(h, w, 3)).astype(np.float32)
    arr = np.clip(paper, 0, 255).astype(np.uint8)
    try:
        from PIL import Image, ImageDraw

        im = Image.fromarray(arr)
        d = ImageDraw.Draw(im)
        # Double frame border
        d.rectangle([10, 10, w - 11, h - 11], outline=accent_rgb, width=5)
        d.rectangle([22, 22, w - 23, h - 23], outline=(78, 70, 58), width=2)
        # Decorative crest emblem
        cx = w // 2
        d.polygon([(cx, 32), (cx + 28, 60), (cx, 88), (cx - 28, 60)], fill=accent_rgb)
        d.polygon([(cx, 44), (cx + 15, 60), (cx, 76), (cx - 15, 60)], outline=(244, 238, 224), width=2)
        d.line([(48, 98), (w - 48, 98)], fill=(110, 98, 84), width=2)
        f_title = _load_pil_font(34)
        f_sub = _load_pil_font(22)
        d.text((cx, 128), brand, fill=(28, 24, 22), font=f_title, anchor='mm')
        d.text((cx, 168), subtitle, fill=accent_rgb, font=f_sub, anchor='mm')
        d.line([(72, 194), (w - 72, 194)], fill=(120, 110, 96), width=2)
        # Crisp barcode block on lower right
        for bi in range(20):
            bx = w - 110 + bi * 4
            bw = 2 if (bi % 3 == 0) else 1
            d.rectangle([bx, 204, bx + bw, 228], fill=(32, 32, 32))
        return np.asarray(im, dtype=np.uint8)
    except ImportError:
        arr[12:18, 12:-12] = accent_rgb
        arr[-18:-12, 12:-12] = accent_rgb
        return arr


def generate_book_cover_texture(
    *,
    title: str = 'MODERN ARCHITECTURE',
    cover_rgb: tuple[int, int, int] = (46, 72, 104),
    accent_rgb: tuple[int, int, int] = (224, 196, 132),
    seed: int = 0,
    size: tuple[int, int] = (384, 384),
) -> np.ndarray:
    """Render a clean linen hardcover book/notebook cover texture."""
    w, h = size
    rng = np.random.default_rng(int(seed) + 47)
    arr = np.full((h, w, 3), cover_rgb, dtype=np.float32)
    arr += rng.normal(0.0, 4.0, size=(h, w, 3)).astype(np.float32)
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    try:
        from PIL import Image, ImageDraw

        im = Image.fromarray(arr)
        d = ImageDraw.Draw(im)
        d.rectangle([18, 18, w - 19, h - 19], outline=accent_rgb, width=4)
        d.rectangle([34, 64, w - 34, 156], fill=(max(0, cover_rgb[0] - 20), max(0, cover_rgb[1] - 20), max(0, cover_rgb[2] - 20)))
        d.line([(48, 178), (w - 48, 178)], fill=accent_rgb, width=3)
        f_title = _load_pil_font(26)
        d.text((w // 2, 110), title, fill=accent_rgb, font=f_title, anchor='mm')
        d.rectangle([48, 218, w - 48, 326], outline=accent_rgb, width=2)
        return np.asarray(im, dtype=np.uint8)
    except ImportError:
        arr[18:24, 18:-18] = accent_rgb
        return arr


def generate_tissue_box_texture(
    *,
    base_rgb: tuple[int, int, int] = (234, 228, 218),
    accent_rgb: tuple[int, int, int] = (118, 146, 156),
    size: tuple[int, int] = (384, 256),
) -> np.ndarray:
    """Render subtle Nordic striped cardstock texture for a tissue box."""
    w, h = size
    arr = np.full((h, w, 3), base_rgb, dtype=np.uint8)
    for y0 in range(0, h, 32):
        arr[y0:y0 + 10, :] = accent_rgb
    return arr


# ---------------------------------------------------------------------------
# Individual procedural household asset builders
# ---------------------------------------------------------------------------

def _build_mug(seed: int) -> ProceduralAsset:
    rng = np.random.default_rng(seed + 101)
    palettes = [
        (0.88, 0.86, 0.82),  # warm cream stoneware
        (0.32, 0.44, 0.48),  # slate blue ceramic
        (0.68, 0.36, 0.28),  # terracotta glaze
        (0.46, 0.54, 0.44),  # sage green ceramic
        (0.22, 0.24, 0.28),  # matte charcoal stoneware
    ]
    col = palettes[int(rng.integers(0, len(palettes)))]
    r_out, r_in, h, t_bot = 0.041, 0.036, 0.095, 0.008
    profile = [
        (0.0, 0.0), (r_out - 0.004, 0.0), (r_out - 0.002, 0.004),
        (r_out, 0.012), (r_out, h - 0.004), (r_out - 0.001, h),
        (0.5 * (r_out + r_in), h + 0.001), (r_in + 0.001, h),
        (r_in, h - 0.004), (r_in, t_bot + 0.004), (r_in - 0.004, t_bot), (0.0, t_bot),
    ]
    v_b, n_b, uv_b, f_b = revolve_profile(profile, sections=44)

    # Curved C-handle swept along cubic Bezier curve
    t_vals = np.linspace(0.0, 1.0, 18)
    p0 = np.array([r_out - 0.003, 0.0, 0.78 * h])
    p1 = np.array([r_out + 0.036, 0.0, 0.82 * h])
    p2 = np.array([r_out + 0.036, 0.0, 0.20 * h])
    p3 = np.array([r_out - 0.003, 0.0, 0.24 * h])
    curve = (
        ((1 - t_vals) ** 3)[:, None] * p0
        + (3 * ((1 - t_vals) ** 2) * t_vals)[:, None] * p1
        + (3 * (1 - t_vals) * (t_vals ** 2))[:, None] * p2
        + (t_vals ** 3)[:, None] * p3
    )
    v_h, n_h, uv_h, f_h = sweep_tube(curve, radius=0.0055, radial_sections=14, cap_ends=True)

    mat = {'shader': 'ceramic', 'base_color': list(col), 'base_roughness': 0.30, 'glaze_ior': 1.52, 'glaze_roughness': 0.07, 'glaze_weight': 0.92}
    return ProceduralAsset(
        category='mug',
        seed=seed,
        submeshes=[
            SubMesh('body', v_b, n_b, uv_b, f_b, mat),
            SubMesh('handle', v_h, n_h, uv_h, f_h, mat),
        ],
        mass_kg=0.28,
        friction=0.75,
    )


def _build_glass_cup(seed: int, *, stemmed: bool = False) -> ProceduralAsset:
    rng = np.random.default_rng(seed + 202)
    if stemmed:
        # Stemware wine glass with physical crystal wall thickness
        profile = [
            (0.0, 0.0), (0.034, 0.0), (0.035, 0.003), (0.008, 0.008),
            (0.0045, 0.018), (0.0045, 0.088), (0.010, 0.098),
            (0.034, 0.125), (0.039, 0.155), (0.035, 0.195), (0.0335, 0.196),
            (0.032, 0.195), (0.036, 0.155), (0.031, 0.126), (0.009, 0.102), (0.0, 0.100),
        ]
        # Conformal liquid meniscus strictly inset by 0.4 mm from inner bowl wall (no wall interpenetration or air gap)
        liq_profile = [
            (0.0, 0.1005), (0.0086, 0.1024), (0.0305, 0.1260), (0.0339, 0.1460),
            (0.0328, 0.1446), (0.0, 0.1440),
        ]
        cat_name = 'wine_glass'
    else:
        # Tapered double-walled drinking glass tumbler
        profile = [
            (0.0, 0.0), (0.030, 0.0), (0.032, 0.003), (0.038, 0.105),
            (0.037, 0.106), (0.0355, 0.105), (0.0295, 0.012), (0.026, 0.010), (0.0, 0.010),
        ]
        # Inner wall interpolates (0.0295, 0.012) -> (0.0355, 0.105) => r=0.03311 at z=0.068; inset by 0.4 mm
        liq_profile = [
            (0.0, 0.0105), (0.0255, 0.0105), (0.0290, 0.0124), (0.0326, 0.0680),
            (0.0315, 0.0668), (0.0, 0.0664),
        ]
        cat_name = 'cup'

    v_g, n_g, uv_g, f_g = revolve_profile(profile, sections=48)
    glass_mat = {'shader': 'dielectric', 'absorption': [0.4, 0.3, 0.5], 'ior': 1.52}
    subs = [SubMesh('glass', v_g, n_g, uv_g, f_g, glass_mat)]

    # 65% of glasses contain water or amber tea/red wine meniscus for visual realism
    if float(rng.random()) < 0.65:
        v_l, n_l, uv_l, f_l = revolve_profile(liq_profile, sections=40)
        liquid_choices = [
            [0.8, 0.4, 0.25],     # clear water
            [45.0, 120.0, 260.0], # warm tea / amber
            [85.0, 420.0, 560.0], # red wine
        ]
        abs_rgb = liquid_choices[2] if stemmed else liquid_choices[int(rng.integers(0, 2))]
        liq_mat = {'shader': 'dielectric', 'absorption': abs_rgb, 'ior': 1.333}
        subs.append(SubMesh('liquid', v_l, n_l, uv_l, f_l, liq_mat))

    return ProceduralAsset(category=cat_name, seed=seed, submeshes=subs, mass_kg=0.22, friction=0.72)


def _build_bottle(seed: int, *, category: str = 'bottle') -> ProceduralAsset:
    rng = np.random.default_rng(seed + 303)
    # Bordeaux-style bottle with real 3 mm glass wall
    profile = [
        (0.0, 0.006), (0.028, 0.004), (0.034, 0.0), (0.037, 0.004),
        (0.038, 0.015), (0.038, 0.165), (0.035, 0.185), (0.023, 0.205),
        (0.0145, 0.222), (0.0145, 0.268), (0.016, 0.270), (0.016, 0.278),
        (0.0145, 0.280), (0.011, 0.280), (0.011, 0.220), (0.020, 0.202),
        (0.034, 0.165), (0.034, 0.016), (0.026, 0.012), (0.0, 0.014),
    ]
    v_g, n_g, uv_g, f_g = revolve_profile(profile, sections=48)
    glass_variants = [
        ([320.0, 150.0, 380.0], (128, 32, 36), 'CHATEAU NORD', 'BORDEAUX 2023'),
        ([220.0, 290.0, 620.0], (160, 112, 36), 'OLIVIA VERDE', 'EXTRA VIRGIN'),
        ([12.0, 8.0, 16.0], (36, 86, 128), 'AQUA PURA', 'SPRING WATER'),
    ]
    abs_rgb, accent, brand, sub = glass_variants[int(rng.integers(0, len(glass_variants)))]
    glass_mat = {'shader': 'dielectric', 'absorption': abs_rgb, 'ior': 1.52}

    # Metallic foil neck capsule: CCW profile strictly clearing outer glass neck/lip (r_lip=0.0160)
    foil_profile = [
        (0.0148, 0.2360), (0.0156, 0.2360), (0.0156, 0.2665), (0.0170, 0.2690),
        (0.0170, 0.2805), (0.0154, 0.2820), (0.0, 0.2820),
        (0.0, 0.2805), (0.0150, 0.2805), (0.0163, 0.2792), (0.0163, 0.2692),
        (0.0148, 0.2668),
    ]
    v_f, n_f, uv_f, f_f = revolve_profile(foil_profile, sections=36)
    foil_col = [accent[0] / 255.0, accent[1] / 255.0, accent[2] / 255.0]
    foil_mat = {'shader': 'omnipbr', 'rgba': [*foil_col, 1.0], 'roughness': 0.28, 'metallic': 0.82}

    # Printed paper label wrapped around cylindrical torso
    v_lb, n_lb, uv_lb, f_lb = cylinder_wrap_mesh(0.0384, 0.048, 0.145, theta_span=1.60 * math.pi, sections=36)
    tex_name = f'{category}_label_{seed}.png'
    label_img = generate_bottle_label_texture(brand=brand, subtitle=sub, accent_rgb=accent, seed=seed)
    label_mat = {'shader': 'omnipbr', 'rgba': [0.94, 0.92, 0.86, 1.0], 'texture': tex_name, 'roughness': 0.78, 'metallic': 0.0}

    return ProceduralAsset(
        category=category,
        seed=seed,
        submeshes=[
            SubMesh('glass_body', v_g, n_g, uv_g, f_g, glass_mat),
            SubMesh('foil_capsule', v_f, n_f, uv_f, f_f, foil_mat),
            SubMesh('paper_label', v_lb, n_lb, uv_lb, f_lb, label_mat),
        ],
        mass_kg=0.62,
        friction=0.65,
        textures={tex_name: label_img},
    )


def _build_bowl(seed: int) -> ProceduralAsset:
    rng = np.random.default_rng(seed + 404)
    palettes = [(0.92, 0.90, 0.85), (0.76, 0.80, 0.78), (0.36, 0.42, 0.50), (0.82, 0.72, 0.64)]
    col = palettes[int(rng.integers(0, len(palettes)))]
    profile = [
        (0.0, 0.002), (0.042, 0.002), (0.044, 0.0), (0.048, 0.0),
        (0.052, 0.008), (0.068, 0.028), (0.080, 0.055), (0.084, 0.074),
        (0.081, 0.076), (0.078, 0.074), (0.074, 0.055), (0.062, 0.030),
        (0.044, 0.012), (0.020, 0.008), (0.0, 0.008),
    ]
    v, n, uv, f = revolve_profile(profile, sections=48)
    mat = {'shader': 'ceramic', 'base_color': list(col), 'base_roughness': 0.28, 'glaze_ior': 1.52, 'glaze_roughness': 0.06, 'glaze_weight': 0.94}
    return ProceduralAsset(category='bowl', seed=seed, submeshes=[SubMesh('body', v, n, uv, f, mat)], mass_kg=0.35, friction=0.70)


def _build_plate(seed: int) -> ProceduralAsset:
    rng = np.random.default_rng(seed + 505)
    palettes = [(0.95, 0.94, 0.91), (0.88, 0.86, 0.82), (0.78, 0.82, 0.84)]
    col = palettes[int(rng.integers(0, len(palettes)))]
    profile = [
        (0.0, 0.003), (0.068, 0.003), (0.072, 0.0), (0.076, 0.0),
        (0.084, 0.005), (0.106, 0.014), (0.124, 0.022), (0.126, 0.024),
        (0.123, 0.025), (0.104, 0.018), (0.082, 0.009), (0.064, 0.007), (0.0, 0.007),
    ]
    v, n, uv, f = revolve_profile(profile, sections=52)
    mat = {'shader': 'ceramic', 'base_color': list(col), 'base_roughness': 0.22, 'glaze_ior': 1.52, 'glaze_roughness': 0.05, 'glaze_weight': 0.95}
    return ProceduralAsset(category='plate', seed=seed, submeshes=[SubMesh('body', v, n, uv, f, mat)], mass_kg=0.42, friction=0.70)


def _build_apple(seed: int) -> ProceduralAsset:
    rng = np.random.default_rng(seed + 606)
    colors = [(0.68, 0.11, 0.09), (0.76, 0.18, 0.10), (0.38, 0.58, 0.15)]
    col = colors[int(rng.integers(0, len(colors)))]
    # Smooth high-resolution shared-vertex parametric apple with organic dimples & 5-lobe symmetry
    n_rings, n_sec = 28, 48
    t_vals = np.linspace(0.0, math.pi, n_rings)
    thetas = np.linspace(0.0, 2.0 * math.pi, n_sec + 1)
    verts, uvs, faces = [], [], []
    # Profile parameterized from bottom dimple (t=0) -> belly -> top shoulder -> stem cavity (t=pi)
    rs = 0.041 * (np.sin(t_vals) ** 0.85) * (1.0 + 0.08 * np.sin(2.0 * t_vals))
    zs = 0.039 - 0.039 * np.cos(t_vals) - 0.0065 * np.exp(-((t_vals - math.pi) / 0.34) ** 2) + 0.0055 * np.exp(-(t_vals / 0.30) ** 2)
    zs -= float(zs.min())  # sit flush on z = 0.0
    for i in range(n_rings):
        ri = float(rs[i])
        zi = float(zs[i])
        v_coord = i / (n_rings - 1)
        for j in range(n_sec + 1):
            th = float(thetas[j])
            lobe = 1.0 + 0.032 * math.cos(5.0 * th) * math.sin(float(t_vals[i]))
            r_eff = ri * lobe
            verts.append([r_eff * math.cos(th), r_eff * math.sin(th), zi])
            uvs.append([j / n_sec, v_coord])
    stride = n_sec + 1
    for i in range(n_rings - 1):
        for j in range(n_sec):
            a = i * stride + j
            b = a + 1
            c = (i + 1) * stride + j + 1
            d = (i + 1) * stride + j
            if rs[i] > 1e-6:
                faces.append([a, b, c])
            if rs[i + 1] > 1e-6:
                faces.append([a, c, d])
    v_a = np.asarray(verts, dtype=np.float32)
    uv_a = np.asarray(uvs, dtype=np.float32)
    f_a = np.asarray(faces, dtype=np.int32)
    n_a = _compute_smooth_normals(v_a, f_a)
    # Weld seam normals across j=0 and j=n_sec so azimuth shading is seamless
    for i in range(n_rings):
        i0, i1 = i * stride, i * stride + n_sec
        avg = n_a[i0] + n_a[i1]
        al = float(np.linalg.norm(avg))
        if al > 1e-8:
            n_a[i0] = n_a[i1] = (avg / al).astype(np.float32)

    # Curved woody stem emerging from stem cavity
    z_cavity = float(zs[-1])
    stem_pts = np.array([
        [0.0, 0.0, z_cavity - 0.002],
        [0.001, 0.001, z_cavity + 0.009],
        [0.005, 0.002, z_cavity + 0.018],
        [0.009, 0.003, z_cavity + 0.024],
    ], dtype=np.float64)
    v_s, n_s, uv_s, f_s = sweep_tube(stem_pts, radius=0.0018, radial_sections=10)

    skin_mat = {'shader': 'ceramic', 'base_color': list(col), 'base_roughness': 0.30, 'glaze_ior': 1.44, 'glaze_roughness': 0.14, 'glaze_weight': 0.72}
    stem_mat = {'shader': 'omnipbr', 'rgba': [0.28, 0.18, 0.10, 1.0], 'roughness': 0.82, 'metallic': 0.0}
    return ProceduralAsset(
        category='apple',
        seed=seed,
        submeshes=[
            SubMesh('fruit', v_a, n_a, uv_a, f_a, skin_mat),
            SubMesh('stem', v_s, n_s, uv_s, f_s, stem_mat),
        ],
        mass_kg=0.18,
        friction=0.80,
    )


def _build_book(seed: int, *, is_notebook: bool = False) -> ProceduralAsset:
    rng = np.random.default_rng(seed + (707 if not is_notebook else 757))
    palettes = [
        ((42, 68, 98), (228, 198, 134), 'DESIGN NOTES' if is_notebook else 'NORDIC HOMES'),
        ((122, 46, 42), (236, 218, 180), 'FIELD JOURNAL' if is_notebook else 'ART & FORM'),
        ((48, 86, 66), (232, 224, 198), 'SKETCHBOOK' if is_notebook else 'BOTANICA'),
        ((52, 54, 60), (218, 214, 206), 'LAB NOTEBOOK' if is_notebook else 'MONOLITH'),
    ]
    cov_rgb, acc_rgb, title = palettes[int(rng.integers(0, len(palettes)))]
    w, d, h = (0.155, 0.215, 0.018) if is_notebook else (0.165, 0.235, 0.028)
    cov_t = 0.0028

    v_bot, n_bot, uv_bot, f_bot = beveled_box(w, d, cov_t, bevel=0.001, z_base=0.0)
    v_top, n_top, uv_top, f_top = beveled_box(w, d, cov_t, bevel=0.001, z_base=h - cov_t)
    v_spn, n_spn, uv_spn, f_spn = beveled_box(0.006, d, h, bevel=0.002, center_xy=(-0.5 * w + 0.003, 0.0), z_base=0.0)
    v_pgs, n_pgs, uv_pgs, f_pgs = beveled_box(w - 0.010, d - 0.008, h - 2.0 * cov_t + 0.0004, bevel=0.0008, center_xy=(0.003, 0.0), z_base=cov_t - 0.0002)

    tex_name = f"{'notebook' if is_notebook else 'book'}_cover_{seed}.png"
    cov_img = generate_book_cover_texture(title=title, cover_rgb=cov_rgb, accent_rgb=acc_rgb, seed=seed)
    c_norm = [cov_rgb[0] / 255.0, cov_rgb[1] / 255.0, cov_rgb[2] / 255.0, 1.0]
    cov_mat = {'shader': 'omnipbr', 'rgba': c_norm, 'texture': tex_name, 'roughness': 0.72, 'metallic': 0.0}
    spn_mat = {'shader': 'omnipbr', 'rgba': c_norm, 'roughness': 0.75, 'metallic': 0.0}
    pg_mat = {'shader': 'omnipbr', 'rgba': [0.94, 0.91, 0.84, 1.0], 'roughness': 0.86, 'metallic': 0.0}

    return ProceduralAsset(
        category='notebook' if is_notebook else 'book',
        seed=seed,
        submeshes=[
            SubMesh('cover_top', v_top, n_top, uv_top, f_top, cov_mat),
            SubMesh('cover_bottom', v_bot, n_bot, uv_bot, f_bot, spn_mat),
            SubMesh('spine', v_spn, n_spn, uv_spn, f_spn, spn_mat),
            SubMesh('pages', v_pgs, n_pgs, uv_pgs, f_pgs, pg_mat),
        ],
        mass_kg=0.32 if is_notebook else 0.45,
        friction=0.75,
        textures={tex_name: cov_img},
    )


def _build_tissue_box(seed: int) -> ProceduralAsset:
    rng = np.random.default_rng(seed + 808)
    accents = [(112, 144, 156), (168, 134, 108), (124, 146, 122)]
    acc = accents[int(rng.integers(0, len(accents)))]
    w, d, h = 0.21, 0.115, 0.088
    v_box, n_box, uv_box, f_box = beveled_box(w, d, h, bevel=0.005, z_base=0.0)
    # Dark recessed oval slot on top
    v_slot, n_slot, uv_slot, f_slot = beveled_box(0.085, 0.026, 0.002, bevel=0.0005, z_base=h - 0.0005)
    # Curved white folded tissue emerging from slot
    ts_x = np.linspace(-0.036, 0.036, 12)
    ts_z = np.linspace(h, h + 0.055, 10)
    gx, gz = np.meshgrid(ts_x, ts_z, indexing='ij')
    t_norm = (gz - h) / 0.055
    gy = 0.018 * np.sin(1.4 * np.pi * t_norm) + 0.006 * np.sin(3.0 * np.pi * (gx / 0.072))
    tv, tuv, tf = [], [], []
    nx, nz = gx.shape
    for i in range(nx):
        for j in range(nz):
            tv.append([gx[i, j], gy[i, j], gz[i, j]])
            tuv.append([i / (nx - 1), j / (nz - 1)])
    for i in range(nx - 1):
        for j in range(nz - 1):
            a, b, c, d_i = i * nz + j, (i + 1) * nz + j, (i + 1) * nz + j + 1, i * nz + j + 1
            tf.append([a, b, c])
            tf.append([a, c, d_i])
    v_t = np.asarray(tv, dtype=np.float32)
    f_t = np.asarray(tf, dtype=np.int32)
    n_t = _compute_smooth_normals(v_t, f_t)
    uv_t = np.asarray(tuv, dtype=np.float32)

    tex_name = f'tissue_box_{seed}.png'
    box_img = generate_tissue_box_texture(accent_rgb=acc)
    box_mat = {'shader': 'omnipbr', 'rgba': [0.92, 0.90, 0.85, 1.0], 'texture': tex_name, 'roughness': 0.68, 'metallic': 0.0}
    slot_mat = {'shader': 'omnipbr', 'rgba': [0.06, 0.06, 0.07, 1.0], 'roughness': 0.85, 'metallic': 0.0}
    tissue_mat = {'shader': 'omnipbr', 'rgba': [0.97, 0.97, 0.96, 1.0], 'roughness': 0.90, 'metallic': 0.0}

    return ProceduralAsset(
        category='tissue_box',
        seed=seed,
        submeshes=[
            SubMesh('box', v_box, n_box, uv_box, f_box, box_mat),
            SubMesh('slot', v_slot, n_slot, uv_slot, f_slot, slot_mat),
            SubMesh('tissue', v_t, n_t, uv_t, f_t, tissue_mat),
        ],
        mass_kg=0.22,
        friction=0.80,
        textures={tex_name: box_img},
    )


def _build_remote(seed: int) -> ProceduralAsset:
    w, d, h = 0.046, 0.175, 0.019
    v_b, n_b, uv_b, f_b = beveled_box(w, d, h, bevel=0.0045, z_base=0.0)
    body_mat = {'shader': 'omnipbr', 'rgba': [0.11, 0.11, 0.12, 1.0], 'roughness': 0.42, 'metallic': 0.08}
    btn_mat = {'shader': 'omnipbr', 'rgba': [0.26, 0.27, 0.29, 1.0], 'roughness': 0.60, 'metallic': 0.0}
    pwr_mat = {'shader': 'omnipbr', 'rgba': [0.76, 0.14, 0.12, 1.0], 'roughness': 0.50, 'metallic': 0.0}

    subs = [SubMesh('body', v_b, n_b, uv_b, f_b, body_mat)]
    # Power button at top-left
    vp, np_, uvp, fp = beveled_box(0.008, 0.008, 0.003, bevel=0.001, center_xy=(-0.011, 0.070), z_base=h - 0.0005)
    subs.append(SubMesh('power_btn', vp, np_, uvp, fp, pwr_mat))
    # Tactile button grid merged into one submesh
    b_vs, b_ns, b_uvs, b_fs = [], [], [], []
    off = 0
    for row_y in np.linspace(-0.055, 0.045, 6):
        for col_x in (-0.012, 0.0, 0.012):
            vv, nn, uu, ff = beveled_box(0.0075, 0.0075, 0.0028, bevel=0.0008, center_xy=(float(col_x), float(row_y)), z_base=h - 0.0005)
            b_vs.append(vv)
            b_ns.append(nn)
            b_uvs.append(uu)
            b_fs.append(ff + off)
            off += len(vv)
    subs.append(SubMesh('buttons', np.vstack(b_vs), np.vstack(b_ns), np.vstack(b_uvs), np.vstack(b_fs), btn_mat))
    return ProceduralAsset(category='remote', seed=seed, submeshes=subs, mass_kg=0.11, friction=0.78)


def _build_pen_holder(seed: int) -> ProceduralAsset:
    rng = np.random.default_rng(seed + 909)
    r_out, r_in, h = 0.042, 0.038, 0.105
    profile = [
        (0.0, 0.0), (r_out - 0.002, 0.0), (r_out, 0.003), (r_out, h - 0.002),
        (r_out - 0.001, h), (r_in + 0.001, h), (r_in, h - 0.002), (r_in, 0.006), (0.0, 0.006),
    ]
    v_c, n_c, uv_c, f_c = revolve_profile(profile, sections=40)
    cup_mat = {'shader': 'omnipbr', 'rgba': [0.22, 0.24, 0.28, 1.0], 'roughness': 0.32, 'metallic': 0.72}
    subs = [SubMesh('cup', v_c, n_c, uv_c, f_c, cup_mat)]

    pen_colors = [(0.86, 0.64, 0.14), (0.18, 0.36, 0.68), (0.72, 0.20, 0.18), (0.20, 0.20, 0.22)]
    for pi in range(4):
        az = float(pi * 1.55 + rng.uniform(-0.25, 0.25))
        p_bot = np.array([-0.014 * math.cos(az), -0.014 * math.sin(az), 0.008])
        p_top = np.array([0.036 * math.cos(az), 0.036 * math.sin(az), 0.158 + float(rng.uniform(-0.01, 0.015))])
        vp, np_, uvp, fp = sweep_tube(np.vstack([p_bot, p_top]), radius=0.0042, radial_sections=12)
        pmat = {'shader': 'omnipbr', 'rgba': [*pen_colors[pi], 1.0], 'roughness': 0.42, 'metallic': 0.05}
        subs.append(SubMesh(f'pen_{pi}', vp, np_, uvp, fp, pmat))

    return ProceduralAsset(category='pen_holder', seed=seed, submeshes=subs, mass_kg=0.24, friction=0.80)


def _build_cloth_item(seed: int, *, category: str = 'napkin') -> ProceduralAsset:
    rng = np.random.default_rng(seed + (1001 if category == 'napkin' else 1051))
    palettes = [
        (0.88, 0.84, 0.76),  # natural oatmeal linen
        (0.72, 0.78, 0.82),  # muted slate blue cotton
        (0.76, 0.78, 0.70),  # sage linen
        (0.84, 0.74, 0.68),  # warm sand cloth
    ]
    col = palettes[int(rng.integers(0, len(palettes)))]
    w, d, t = (0.18, 0.18, 0.010) if category == 'napkin' else (0.22, 0.17, 0.014)
    v, n, uv, f = folded_cloth_mesh(w, d, thickness=t, nx=24, ny=24, seed=seed)

    albedo, normal, rough = generate_woven_fabric_maps(col, size=256, weave_period=8, seed=seed)
    alb_name = f'{category}_alb_{seed}.png'
    nor_name = f'{category}_nor_{seed}.png'
    rgh_name = f'{category}_rgh_{seed}.png'

    mat = {
        'shader': 'fabric',
        'fabric_tint': [1.0, 1.0, 1.0],
        'rgba': [*col, 1.0],
        'texture': alb_name,
        'normal_texture': nor_name,
        'roughness_texture': rgh_name,
        'roughness': 0.88,
        'bump_factor': 1.0,
        'sheen_weight': 0.18,
    }
    return ProceduralAsset(
        category=category,
        seed=seed,
        submeshes=[SubMesh('cloth', v, n, uv, f, mat)],
        mass_kg=0.06 if category == 'napkin' else 0.12,
        friction=0.92 if category == 'napkin' else 0.90,
        deformable=True,
        textures={alb_name: albedo, nor_name: normal, rgh_name: rough},
    )


def pleated_curtain_panel_mesh(
    width: float,
    height: float,
    *,
    x_center: float = 0.0,
    y_offset: float = 0.0,
    z_bottom: float = 0.0,
    n_pleats: int = 6,
    pleat_depth: float = 0.038,
    nx: int = 48,
    nz: int = 20,
    seed: int = 0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Generate a single-sheet pleated curtain drape panel oriented with +Y facing into the room.

    Vertices are laid out as a structured (nx, nz) grid (`j = nz - 1` is the top rod-pinned row),
    directly compatible with Newton VBD/Style3D cloth and MuJoCo <flexcomp> cloth solvers.
    """
    rng = np.random.default_rng(int(seed) + 131)
    phase = float(rng.uniform(0.0, 0.4))
    u = np.linspace(0.0, 1.0, nx)
    v = np.linspace(0.0, 1.0, nz)
    gu, gv = np.meshgrid(u, v, indexing='ij')

    # Natural drapery: taut pinched pleats near top rod (gv=1), slightly softer relaxed wave near floor hem (gv=0)
    relax = 1.0 + 0.18 * (1.0 - gv) ** 1.4
    pleat = np.sin(2.0 * math.pi * float(n_pleats) * gu + phase)
    secondary = 0.12 * np.sin(4.0 * math.pi * float(n_pleats) * gu + 0.7)
    gx = x_center + (gu - 0.5) * float(width) * (1.0 + 0.04 * (1.0 - gv))
    gy = float(y_offset) + 0.5 * float(pleat_depth) * (1.0 + relax * (pleat + secondary))
    gz = float(z_bottom) + gv * float(height)

    verts = np.stack([gx, gy, gz], axis=-1).reshape(-1, 3).astype(np.float32)
    uvs = np.stack([gu * max(1.0, width * 3.0), gv * max(1.0, height * 2.5)], axis=-1).reshape(-1, 2).astype(np.float32)

    faces = []
    for i in range(nx - 1):
        for j in range(nz - 1):
            a = i * nz + j
            b = (i + 1) * nz + j
            c = (i + 1) * nz + (j + 1)
            d = i * nz + (j + 1)
            # Outward normal along +Y (room interior): (b - a) = +X, (d - a) = +Z -> (+X) x (+Z) = -Y, so flip to (a, c, b) / (a, d, c)
            faces.append([a, c, b])
            faces.append([a, d, c])
    f_arr = np.asarray(faces, dtype=np.int32)
    n_arr = _compute_smooth_normals(verts, f_arr)
    return verts, n_arr, uvs, f_arr


def build_procedural_curtain_pair(
    window_width_m: float = 1.60,
    curtain_height_m: float = 2.35,
    *,
    seed: int = 0,
    rod_overhang_m: float = 0.16,
    panel_coverage: float = 0.28,
    include_sheer: bool = True,
) -> ProceduralAsset:
    """Build a complete procedural curtain assembly (metal rod + finials + brackets + pleated drapes + inner sheers).

    Local frame: X centered on window width, Y=0 at interior wall plane (+Y into room), Z=0 at curtain bottom hem.
    """
    rng = np.random.default_rng(int(seed) + 1201)
    drape_palettes = [
        (0.82, 0.79, 0.74),  # warm oatmeal linen
        (0.74, 0.76, 0.74),  # soft sage-grey linen
        (0.78, 0.75, 0.70),  # sand beige weave
        (0.66, 0.70, 0.74),  # muted slate linen
    ]
    col = drape_palettes[int(rng.integers(0, len(drape_palettes)))]
    rod_half = 0.5 * float(window_width_m) + float(rod_overhang_m)
    rod_z = float(curtain_height_m) + 0.024
    rod_y = 0.072

    # Curtain rod + end finials + 2 wall brackets
    rod_pts = np.array([[-rod_half - 0.03, rod_y, rod_z], [rod_half + 0.03, rod_y, rod_z]], dtype=np.float64)
    v_rod, n_rod, uv_rod, f_rod = sweep_tube(rod_pts, radius=0.011, radial_sections=14, cap_ends=True)
    # Left/right decorative finials + wall brackets
    fin_l = np.array([[-rod_half - 0.045, rod_y, rod_z], [-rod_half - 0.025, rod_y, rod_z]], dtype=np.float64)
    fin_r = np.array([[rod_half + 0.025, rod_y, rod_z], [rod_half + 0.045, rod_y, rod_z]], dtype=np.float64)
    br_l = np.array([[-rod_half + 0.06, 0.0, rod_z], [-rod_half + 0.06, rod_y, rod_z]], dtype=np.float64)
    br_r = np.array([[rod_half - 0.06, 0.0, rod_z], [rod_half - 0.06, rod_y, rod_z]], dtype=np.float64)
    parts_hw = [
        (v_rod, n_rod, uv_rod, f_rod),
        sweep_tube(fin_l, radius=0.020, radial_sections=12, cap_ends=True),
        sweep_tube(fin_r, radius=0.020, radial_sections=12, cap_ends=True),
        sweep_tube(br_l, radius=0.008, radial_sections=10, cap_ends=True),
        sweep_tube(br_r, radius=0.008, radial_sections=10, cap_ends=True),
    ]
    vh, nh, uvh, fh, voff = [], [], [], [], 0
    for pv, pn, puv, pf in parts_hw:
        vh.append(pv)
        nh.append(pn)
        uvh.append(puv)
        fh.append(pf + voff)
        voff += len(pv)
    v_hw = np.vstack(vh).astype(np.float32)
    n_hw = np.vstack(nh).astype(np.float32)
    uv_hw = np.vstack(uvh).astype(np.float32)
    f_hw = np.vstack(fh).astype(np.int32)
    hw_mat = {'shader': 'omnipbr', 'rgba': [0.16, 0.14, 0.12, 1.0], 'roughness': 0.32, 'metallic': 0.85}

    # Left & right pleated side drapes (framing the window while keeping >=65% glazing clear for daylight)
    total_span = 2.0 * rod_half
    panel_w = max(0.32, min(0.75, total_span * float(panel_coverage)))
    x_left = -rod_half + 0.5 * panel_w + 0.02
    x_right = rod_half - 0.5 * panel_w - 0.02
    v_dl, n_dl, uv_dl, f_dl = pleated_curtain_panel_mesh(
        panel_w, curtain_height_m, x_center=x_left, y_offset=rod_y - 0.020, z_bottom=0.0,
        n_pleats=6, pleat_depth=0.044, nx=44, nz=20, seed=seed,
    )
    v_dr, n_dr, uv_dr, f_dr = pleated_curtain_panel_mesh(
        panel_w, curtain_height_m, x_center=x_right, y_offset=rod_y - 0.020, z_bottom=0.0,
        n_pleats=6, pleat_depth=0.044, nx=44, nz=20, seed=seed + 7,
    )

    albedo, normal, rough = generate_woven_fabric_maps(col, size=256, weave_period=6, seed=seed + 55)
    alb_name = f'curtain_alb_{seed}.png'
    nor_name = f'curtain_nor_{seed}.png'
    rgh_name = f'curtain_rgh_{seed}.png'
    drape_mat = {
        'shader': 'fabric',
        'fabric_tint': [1.0, 1.0, 1.0],
        'rgba': [*col, 1.0],
        'texture': alb_name,
        'normal_texture': nor_name,
        'roughness_texture': rgh_name,
        'roughness': 0.86,
        'bump_factor': 0.9,
        'sheen_weight': 0.22,
    }
    subs = [
        SubMesh('rod_hardware', v_hw, n_hw, uv_hw, f_hw, hw_mat),
        SubMesh('drape_left', v_dl, n_dl, uv_dl, f_dl, drape_mat),
        SubMesh('drape_right', v_dr, n_dr, uv_dr, f_dr, drape_mat),
    ]

    textures: dict[str, np.ndarray] = {alb_name: albedo, nor_name: normal, rgh_name: rough}
    if include_sheer:
        # Soft ivory inner sheer margins tucked behind main drapes (never darkens window daylight)
        sheer_w = max(0.22, min(0.45, panel_w * 0.72))
        v_sl, n_sl, uv_sl, f_sl = pleated_curtain_panel_mesh(
            sheer_w, curtain_height_m - 0.01, x_center=x_left + 0.14 * panel_w, y_offset=0.022, z_bottom=0.01,
            n_pleats=8, pleat_depth=0.022, nx=36, nz=16, seed=seed + 11,
        )
        v_sr, n_sr, uv_sr, f_sr = pleated_curtain_panel_mesh(
            sheer_w, curtain_height_m - 0.01, x_center=x_right - 0.14 * panel_w, y_offset=0.022, z_bottom=0.01,
            n_pleats=8, pleat_depth=0.022, nx=36, nz=16, seed=seed + 13,
        )
        sheer_mat = {
            'shader': 'omnipbr',
            'rgba': [0.96, 0.95, 0.92, 1.0],
            'roughness': 0.92,
            'metallic': 0.0,
            'no_shadow': True,
        }
        subs.append(SubMesh('sheer_left', v_sl, n_sl, uv_sl, f_sl, sheer_mat))
        subs.append(SubMesh('sheer_right', v_sr, n_sr, uv_sr, f_sr, sheer_mat))

    return ProceduralAsset(
        category='curtain',
        seed=seed,
        submeshes=subs,
        mass_kg=1.80,
        friction=0.85,
        deformable=True,
        textures=textures,
    )


def build_procedural_asset(category: str, *, seed: int = 0, fallback_to_mug: bool = False) -> ProceduralAsset:
    """Build a physically calibrated, multi-part procedural household asset with custom MDL materials."""
    cat = str(category or '').strip().lower()
    if cat == 'mug':
        return _build_mug(seed)
    if cat == 'cup':
        return _build_glass_cup(seed, stemmed=False)
    if cat == 'wine_glass':
        return _build_glass_cup(seed, stemmed=True)
    if cat in ('bottle', 'wine_bottle'):
        return _build_bottle(seed, category=cat)
    if cat == 'bowl':
        return _build_bowl(seed)
    if cat == 'plate':
        return _build_plate(seed)
    if cat == 'apple':
        return _build_apple(seed)
    if cat == 'book':
        return _build_book(seed, is_notebook=False)
    if cat == 'notebook':
        return _build_book(seed, is_notebook=True)
    if cat == 'tissue_box':
        return _build_tissue_box(seed)
    if cat == 'remote':
        return _build_remote(seed)
    if cat == 'pen_holder':
        return _build_pen_holder(seed)
    if cat == 'napkin':
        return _build_cloth_item(seed, category='napkin')
    if cat == 'kitchen_towel':
        return _build_cloth_item(seed, category='kitchen_towel')
    if cat == 'curtain':
        return build_procedural_curtain_pair(seed=seed)
    if fallback_to_mug:
        return _build_mug(seed)
    raise ValueError(f'Unsupported procedural asset category: {category!r}')


# ---------------------------------------------------------------------------
# OpenUSD material + mesh authoring helpers (shared by ovrtx_render & standalone export)
# ---------------------------------------------------------------------------

NON_COLLIDER_SUBMESHES = frozenset({'paper_label', 'foil_capsule', 'liquid', 'tissue', 'slot', 'buttons'})
CONCAVE_CONTAINER_CATEGORIES = frozenset({'bowl', 'mug', 'cup', 'wine_glass', 'pen_holder'})


def _stage_asset_ref(stage, target_path: Path) -> str:
    """Return a portable POSIX relative path from the stage root layer when backed on disk."""
    resolved = target_path.resolve()
    try:
        real_path = stage.GetRootLayer().realPath
    except Exception:
        real_path = ''
    if real_path:
        try:
            rel = os.path.relpath(resolved, Path(real_path).resolve().parent).replace('\\', '/')
            if not rel.startswith('../') and not rel.startswith('./'):
                rel = './' + rel
            return rel
        except ValueError:
            pass
    return resolved.as_posix()


def ensure_mdl_shaders(out_dir: Path) -> Path:
    """Copy RoboHome custom MDL shaders next to the USD stage so OVRTX resolves relative MDL paths."""
    mdl_dst = out_dir / 'mdl'
    mdl_dst.mkdir(parents=True, exist_ok=True)
    if MDL_DIR.is_dir():
        for src in MDL_DIR.glob('*.mdl'):
            dst = mdl_dst / src.name
            if not dst.exists() or src.stat().st_mtime_ns > dst.stat().st_mtime_ns:
                shutil.copy2(src, dst)
    return mdl_dst


def materialize_asset_textures(asset: ProceduralAsset, tex_dir: Path) -> dict[str, Path]:
    """Atomically write procedural RGB textures to PNG files inside tex_dir and return filename -> Path map."""
    from PIL import Image

    tex_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for fname, arr in asset.textures.items():
        p = tex_dir / fname
        tmp = p.with_name(f'.{p.stem}.{os.getpid()}.tmp.png')
        try:
            Image.fromarray(arr).save(tmp, format='PNG', compress_level=1)
            os.replace(tmp, p)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        out[fname] = p.resolve()
    return out


def bind_procedural_material(
    stage,
    mat_path: str,
    mat_spec: dict[str, Any],
    *,
    mdl_dir: Path,
    tex_map: dict[str, Path],
    opt_pbr: bool = True,
):
    """Create a UsdShade.Material using custom RoboHome MDL shaders (or OmniPBR/UsdPreviewSurface)."""
    from pxr import Gf, Sdf, UsdShade

    mat = UsdShade.Material.Define(stage, mat_path)
    sh = UsdShade.Shader.Define(stage, mat_path + '/Shader')
    kind = str(mat_spec.get('shader', 'omnipbr')).lower()

    if not opt_pbr:
        sh.CreateIdAttr('UsdPreviewSurface')
        rgba = mat_spec.get('rgba') or mat_spec.get('base_color') or [0.8, 0.8, 0.8]
        sh.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(float(rgba[0]), float(rgba[1]), float(rgba[2])))
        sh.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('roughness', 0.4)))
        sh.CreateInput('metallic', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('metallic', 0.0)))
        if kind == 'dielectric':
            sh.CreateInput('opacity', Sdf.ValueTypeNames.Float).Set(0.25)
        mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), 'surface')
        return mat

    sh.CreateImplementationSourceAttr(UsdShade.Tokens.sourceAsset)

    if kind == 'dielectric':
        mdl_ref = _stage_asset_ref(stage, mdl_dir / 'RoboHomeDielectric.mdl')
        sub_id = 'RoboHomeFrostedDielectric' if float(mat_spec.get('roughness', 0.0)) > 1e-4 else 'RoboHomeDielectric'
        sh.SetSourceAsset(Sdf.AssetPath(mdl_ref), 'mdl')
        sh.SetSourceAssetSubIdentifier(sub_id, 'mdl')
        ab = mat_spec.get('absorption', [0.4, 0.3, 0.5])
        sh.CreateInput('absorption', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(float(ab[0]), float(ab[1]), float(ab[2])))
        sh.CreateInput('dielectric_ior', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('ior', 1.52)))
        if sub_id == 'RoboHomeFrostedDielectric':
            sh.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('roughness', 0.08)))
    elif kind == 'ceramic':
        mdl_ref = _stage_asset_ref(stage, mdl_dir / 'RoboHomeCeramic.mdl')
        sh.SetSourceAsset(Sdf.AssetPath(mdl_ref), 'mdl')
        sh.SetSourceAssetSubIdentifier('RoboHomeCeramic', 'mdl')
        bc = mat_spec.get('base_color', [0.92, 0.90, 0.86])
        sh.CreateInput('base_color', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(float(bc[0]), float(bc[1]), float(bc[2])))
        sh.CreateInput('base_roughness', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('base_roughness', 0.30)))
        sh.CreateInput('glaze_ior', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('glaze_ior', 1.52)))
        sh.CreateInput('glaze_roughness', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('glaze_roughness', 0.07)))
        sh.CreateInput('glaze_weight', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('glaze_weight', 0.92)))
    elif kind == 'fabric':
        mdl_ref = _stage_asset_ref(stage, mdl_dir / 'RoboHomeFabric.mdl')
        sh.SetSourceAsset(Sdf.AssetPath(mdl_ref), 'mdl')
        sh.SetSourceAssetSubIdentifier('RoboHomeFabric', 'mdl')
        ft = mat_spec.get('fabric_tint', [1.0, 1.0, 1.0])
        sh.CreateInput('fabric_tint', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(float(ft[0]), float(ft[1]), float(ft[2])))
        sh.CreateInput('roughness_constant', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('roughness', 0.86)))
        sh.CreateInput('bump_factor', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('bump_factor', 1.0)))
        sh.CreateInput('sheen_weight', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('sheen_weight', 0.16)))
        if mat_spec.get('texture') and mat_spec['texture'] in tex_map:
            inp = sh.CreateInput('albedo', Sdf.ValueTypeNames.Asset)
            inp.Set(Sdf.AssetPath(_stage_asset_ref(stage, tex_map[mat_spec['texture']])))
            inp.GetAttr().SetColorSpace('sRGB')
        if mat_spec.get('normal_texture') and mat_spec['normal_texture'] in tex_map:
            ninp = sh.CreateInput('normal_map', Sdf.ValueTypeNames.Asset)
            ninp.Set(Sdf.AssetPath(_stage_asset_ref(stage, tex_map[mat_spec['normal_texture']])))
            ninp.GetAttr().SetColorSpace('raw')
        if mat_spec.get('roughness_texture') and mat_spec['roughness_texture'] in tex_map:
            rinp = sh.CreateInput('roughness_map', Sdf.ValueTypeNames.Asset)
            rinp.Set(Sdf.AssetPath(_stage_asset_ref(stage, tex_map[mat_spec['roughness_texture']])))
            rinp.GetAttr().SetColorSpace('raw')
    else:
        sh.SetSourceAsset(Sdf.AssetPath('OmniPBR.mdl'), 'mdl')
        sh.SetSourceAssetSubIdentifier('OmniPBR', 'mdl')
        rgba = mat_spec.get('rgba', [0.75, 0.75, 0.75, 1.0])
        if mat_spec.get('texture') and mat_spec['texture'] in tex_map:
            inp = sh.CreateInput('diffuse_texture', Sdf.ValueTypeNames.Asset)
            inp.Set(Sdf.AssetPath(_stage_asset_ref(stage, tex_map[mat_spec['texture']])))
            inp.GetAttr().SetColorSpace('sRGB')
            sh.CreateInput('diffuse_tint', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(1.0, 1.0, 1.0))
        else:
            sh.CreateInput('diffuse_color_constant', Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(float(rgba[0]), float(rgba[1]), float(rgba[2]))
            )
        sh.CreateInput('reflection_roughness_constant', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('roughness', 0.55)))
        sh.CreateInput('reflection_roughness_texture_influence', Sdf.ValueTypeNames.Float).Set(0.0)
        sh.CreateInput('metallic_constant', Sdf.ValueTypeNames.Float).Set(float(mat_spec.get('metallic', 0.0)))

    mat.CreateSurfaceOutput('mdl').ConnectToSource(sh.ConnectableAPI(), 'out')
    mat.CreateDisplacementOutput('mdl').ConnectToSource(sh.ConnectableAPI(), 'out')
    mat.CreateVolumeOutput('mdl').ConnectToSource(sh.ConnectableAPI(), 'out')
    return mat


def author_procedural_asset_in_stage(
    stage,
    prim_root: str,
    asset: ProceduralAsset,
    *,
    pos_xyz: tuple[float, float, float],
    yaw_rad: float,
    mdl_dir: Path,
    tex_dir: Path,
    looks_prefix: str = '/World/Looks/Procedural',
    opt_pbr: bool = True,
    add_physics: bool = False,
    mass_kg_override: float | None = None,
    friction_override: float | None = None,
) -> int:
    """Author a ProceduralAsset into an OpenUSD stage at (pos_xyz, yaw_rad) with custom MDL shaders."""
    from pxr import Gf, Sdf, UsdGeom, UsdPhysics, UsdShade, Vt

    tex_map = materialize_asset_textures(asset, tex_dir)
    root_xf = UsdGeom.Xform.Define(stage, prim_root)
    UsdGeom.Xformable(root_xf).AddTranslateOp().Set(Gf.Vec3d(float(pos_xyz[0]), float(pos_xyz[1]), float(pos_xyz[2])))
    if abs(yaw_rad) > 1e-5:
        UsdGeom.Xformable(root_xf).AddRotateZOp().Set(float(math.degrees(yaw_rad)))

    phys_mat = None
    if add_physics:
        eff_mass = float(mass_kg_override if mass_kg_override is not None else asset.mass_kg)
        eff_fric = float(friction_override if friction_override is not None else asset.friction)
        UsdPhysics.RigidBodyAPI.Apply(root_xf.GetPrim())
        mass_api = UsdPhysics.MassAPI.Apply(root_xf.GetPrim())
        mass_api.CreateMassAttr(eff_mass)
        phys_mat = UsdShade.Material.Define(stage, f'{prim_root}/PhysicsMaterial')
        pmat_api = UsdPhysics.MaterialAPI.Apply(phys_mat.GetPrim())
        pmat_api.CreateStaticFrictionAttr(eff_fric)
        pmat_api.CreateDynamicFrictionAttr(eff_fric)
        pmat_api.CreateRestitutionAttr(0.05)

    UsdGeom.Scope.Define(stage, looks_prefix)
    safe_tag = prim_root.strip('/').replace('/', '_')
    is_concave = asset.category in CONCAVE_CONTAINER_CATEGORIES

    for sidx, sm in enumerate(asset.submeshes):
        mpath = f'{prim_root}/{sm.name}'
        mp = UsdGeom.Mesh.Define(stage, mpath)
        mp.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(sm.vertices, np.float32)))
        mp.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(sm.faces), 3, np.int32)))
        mp.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.ascontiguousarray(sm.faces, np.int32).reshape(-1)))
        mp.CreateSubdivisionSchemeAttr('none')
        # Keep dielectrics single-sided so refractive ray entry/exit normals stay exact!
        is_diel = str(sm.material.get('shader', '')).lower() == 'dielectric'
        mp.CreateDoubleSidedAttr(not is_diel)
        if len(sm.normals) == len(sm.vertices):
            mp.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(sm.normals, np.float32)))
            mp.SetNormalsInterpolation('vertex')
        if len(sm.uvs) == len(sm.vertices):
            UsdGeom.PrimvarsAPI(mp).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, 'vertex').Set(
                Vt.Vec2fArray.FromNumpy(np.ascontiguousarray(sm.uvs, np.float32))
            )
        mat_path = f'{looks_prefix}/{safe_tag}_{sidx}_{sm.name}'
        mat = bind_procedural_material(stage, mat_path, sm.material, mdl_dir=mdl_dir, tex_map=tex_map, opt_pbr=opt_pbr)
        bind_api = UsdShade.MaterialBindingAPI.Apply(mp.GetPrim())
        bind_api.Bind(mat)
        if sm.material.get('no_shadow'):
            UsdGeom.PrimvarsAPI(mp).CreatePrimvar('doNotCastShadows', Sdf.ValueTypeNames.Bool).Set(True)
        if add_physics and sm.name not in NON_COLLIDER_SUBMESHES:
            UsdPhysics.CollisionAPI.Apply(mp.GetPrim())
            approx = 'convexDecomposition' if (is_concave and sidx == 0) else 'convexHull'
            UsdPhysics.MeshCollisionAPI.Apply(mp.GetPrim()).CreateApproximationAttr(approx)
            if phys_mat is not None:
                bind_api.Bind(phys_mat, materialPurpose='physics')

    return len(asset.submeshes)


def export_standalone_asset(
    category: str,
    out_dir: Path,
    *,
    seed: int = 0,
    write_usd: bool = True,
    write_obj: bool = True,
) -> dict[str, Any]:
    """Generate and export a standalone procedural household asset (.usdc + .obj + metadata)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    asset = build_procedural_asset(category, seed=seed)
    tex_dir = out_dir / 'textures'
    tex_map = materialize_asset_textures(asset, tex_dir)
    lo, hi = asset.bounds

    obj_written = None
    if write_obj:
        obj_path = out_dir / f'{asset.category}.obj'
        lines: list[str] = [f'# RoboHome procedural asset: {asset.category} (seed={seed})']
        v_off = 1
        for sm in asset.submeshes:
            lines.append(f'o {sm.name}')
            for v in sm.vertices:
                lines.append(f'v {v[0]:.6f} {v[1]:.6f} {v[2]:.6f}')
            for t in sm.uvs:
                lines.append(f'vt {t[0]:.6f} {t[1]:.6f}')
            for n in sm.normals:
                lines.append(f'vn {n[0]:.5f} {n[1]:.5f} {n[2]:.5f}')
            for tri in sm.faces:
                a, b, c = int(tri[0]) + v_off, int(tri[1]) + v_off, int(tri[2]) + v_off
                lines.append(f'f {a}/{a}/{a} {b}/{b}/{b} {c}/{c}/{c}')
            v_off += len(sm.vertices)
        obj_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        obj_written = str(obj_path)

    usd_written = None
    if write_usd:
        try:
            from pxr import Usd, UsdGeom
        except ImportError as exc:
            raise RuntimeError('OpenUSD (pxr) is required when write_usd=True; pass --no-usd to skip') from exc
        mdl_dir = ensure_mdl_shaders(out_dir)
        usd_path = out_dir / f'{asset.category}.usdc'
        st = Usd.Stage.CreateNew(str(usd_path))
        UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(st, 1.0)
        world = UsdGeom.Xform.Define(st, '/World')
        st.SetDefaultPrim(world.GetPrim())
        author_procedural_asset_in_stage(
            st, f'/World/{asset.category}', asset,
            pos_xyz=(0.0, 0.0, 0.0), yaw_rad=0.0,
            mdl_dir=mdl_dir, tex_dir=tex_dir,
            opt_pbr=True, add_physics=True,
        )
        st.GetRootLayer().Save()
        del st
        usd_written = str(usd_path)

    meta = {
        'schema': 'robohome.procedural_asset.v1',
        'category': asset.category,
        'seed': int(seed),
        'n_submeshes': len(asset.submeshes),
        'n_vertices': sum(len(s.vertices) for s in asset.submeshes),
        'n_triangles': sum(len(s.faces) for s in asset.submeshes),
        'mass_kg': asset.mass_kg,
        'friction': asset.friction,
        'deformable': asset.deformable,
        'bounds_lo_m': [round(float(x), 5) for x in lo],
        'bounds_hi_m': [round(float(x), 5) for x in hi],
        'textures': sorted(tex_map.keys()),
        'usd': usd_written,
        'obj': obj_written,
    }
    (out_dir / f'{asset.category}_meta.json').write_text(json.dumps(meta, indent=2) + '\n', encoding='utf-8')
    return meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--category', required=True, choices=list(SUPPORTED_CATEGORIES))
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--no-usd', action='store_true')
    ap.add_argument('--no-obj', action='store_true')
    args = ap.parse_args(argv)
    meta = export_standalone_asset(
        args.category, args.out, seed=args.seed,
        write_usd=not args.no_usd, write_obj=not args.no_obj,
    )
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
