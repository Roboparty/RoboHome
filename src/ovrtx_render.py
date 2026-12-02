"""Whole-home OVRTX PathTracing renderer for RoboHome scenes.

Builds a USD stage with full OmniPBR/OmniGlass materials, closed ceilings,
window-top sky portals, per-room area-scaled practical ceiling lights,
albedo-adaptive physical exposure, ACES Filmic tonemapping, and OptiX
denoising, then renders obstacle-cleared interior room views via `ovrtx`.

Usage:
  # Render directly from a saved RoboHome .blend + manifest:
  python3 src/ovrtx_render.py --blend SCENE.blend --manifest composition_manifest.runtime.json --out OUT_DIR

  # Or render from a pre-exported export_pbr_scene.py directory:
  python3 src/ovrtx_render.py --export EXPORT_DIR --manifest composition_manifest.runtime.json --out OUT_DIR

Hardware requirement: NVIDIA RT-Core GPU with `ovrtx`, `pxr`, `numpy`, and `PIL`.
Select the GPU via `--gpu` / `RHG_OVRTX_GPU` (active_cuda_gpus); avoid setting CUDA_VISIBLE_DEVICES.
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

os.environ.setdefault('NVIDIA_OMNIVERSE_PRODUCT_TELEMETRY_DISABLED', '1')
os.environ.setdefault('VK_ICD_FILENAMES', '/usr/share/vulkan/icd.d/nvidia_icd.json')

import numpy as np


ROOM_TYPE_ALIASES = {
    'living': 'living_room',
    'living_room': 'living_room',
    'kitchen': 'kitchen',
    'dining': 'dining_room',
    'dining_room': 'dining_room',
    'master': 'master_bedroom',
    'master_bedroom': 'master_bedroom',
    'bedroom': 'bedroom',
    'second_bedroom': 'bedroom',
    'guest_bedroom': 'bedroom',
    'bath': 'bathroom',
    'bathroom': 'bathroom',
    'balcony': 'balcony',
    'hallway': 'hallway',
}

PRIMARY_ROOM_VIEWS = (
    ('living_room', 'room_living'),
    ('kitchen', 'room_kitchen'),
    ('dining_room', 'room_dining'),
    ('master_bedroom', 'room_master'),
)


def load_export_json(export_dir: Path) -> dict:
    for name in ('export.json', 'export_pbr.json'):
        candidate = export_dir / name
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding='utf-8'))
    raise FileNotFoundError(f'No export.json or export_pbr.json in {export_dir}')


def normalize_rooms(manifest: dict | None) -> list[dict]:
    """Extract normalized room dicts from RoboHome or HomeParty scene manifests.

    Supports:
      - RoboHome `composition_manifest.runtime.json` (`floor_plan.rooms`: room_id/room_type/bounds_m)
      - RoboHome `SceneManifest.v16.json` (`rooms` or `floor_plan.rooms`)
      - HomeParty `home.json` (`rooms`: name/type/bounds/area_m2/free_spots)
    """
    if not isinstance(manifest, dict):
        return []
    raw_rooms = None
    floor_plan = manifest.get('floor_plan')
    if isinstance(floor_plan, dict) and isinstance(floor_plan.get('rooms'), list):
        raw_rooms = floor_plan['rooms']
    elif isinstance(manifest.get('rooms'), list):
        raw_rooms = manifest['rooms']
    if not raw_rooms:
        return []

    out = []
    for idx, r in enumerate(raw_rooms):
        if not isinstance(r, dict):
            continue
        bounds = r.get('bounds_m') or r.get('bounds')
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
            continue
        x0, y0, x1, y1 = [float(v) for v in bounds]
        if x1 <= x0 or y1 <= y0:
            continue
        raw_type = str(r.get('room_type') or r.get('type') or '').strip().lower()
        rtype = ROOM_TYPE_ALIASES.get(raw_type, raw_type or 'room')
        rid = str(r.get('room_id') or r.get('name') or f'{rtype}_{idx}')
        area = float(r.get('area_m2') or ((x1 - x0) * (y1 - y0)))
        out.append(
            dict(
                room_id=rid,
                type=rtype,
                bounds=[x0, y0, x1, y1],
                area_m2=area,
                free_spots=list(r.get('free_spots') or []),
            )
        )
    return out


def _ensure_png(tex_dir: Path, png_cache: Path, filename: str | None) -> Path | None:
    if not filename:
        return None
    direct = tex_dir / filename
    if direct.exists():
        return direct.resolve()
    npy = tex_dir / (Path(filename).stem + '.npy')
    cached = png_cache / filename
    if cached.exists() and cached.stat().st_size > 0:
        if not npy.exists() or cached.stat().st_mtime_ns >= npy.stat().st_mtime_ns:
            return cached.resolve()
    if npy.exists():
        from PIL import Image

        png_cache.mkdir(parents=True, exist_ok=True)
        arr = np.load(npy)
        tmp = png_cache / f'.{cached.stem}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp.png'
        try:
            Image.fromarray(arr).save(tmp, compress_level=1)
            os.replace(tmp, cached)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        return cached.resolve()
    return None


def read_obj(path: Path):
    """Fast ASCII OBJ parser avoiding slow line-by-line np.loadtxt overhead."""
    v, vt, vn, f = [], [], [], []
    with path.open('r', encoding='utf-8') as fh:
        for line in fh:
            if line.startswith('v '):
                parts = line.split()
                v.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith('vt '):
                parts = line.split()
                vt.append((float(parts[1]), float(parts[2])))
            elif line.startswith('vn '):
                parts = line.split()
                vn.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith('f '):
                parts = line.split()
                if len(parts) >= 4:
                    f.append((
                        int(parts[1].split('/', 1)[0]) - 1,
                        int(parts[2].split('/', 1)[0]) - 1,
                        int(parts[3].split('/', 1)[0]) - 1,
                    ))
    verts = np.asarray(v, dtype=np.float32).reshape(-1, 3) if v else np.zeros((0, 3), np.float32)
    uvs = np.asarray(vt, dtype=np.float32).reshape(-1, 2) if vt else None
    norms = np.asarray(vn, dtype=np.float32).reshape(-1, 3) if vn else None
    faces = np.asarray(f, dtype=np.int32).reshape(-1, 3) if f else np.zeros((0, 3), np.int32)
    return verts, uvs, norms, faces


def _is_archive_fresh(npz_path: Path, export_dir: Path, parts: list[dict]) -> bool:
    """Verify binary mesh archive is valid and at least as new as any existing source OBJs."""
    if not npz_path.is_file() or npz_path.stat().st_size == 0:
        return False
    mesh_dir = export_dir / 'meshes'
    if not mesh_dir.is_dir():
        # Binary-only export: meshes_bin.npz is the authoritative mesh source
        return True
    npz_mtime = npz_path.stat().st_mtime_ns
    for p in parts:
        fname = p.get('file')
        if not fname:
            continue
        obj_path = mesh_dir / fname
        if obj_path.is_file() and obj_path.stat().st_mtime_ns > npz_mtime:
            return False
    return True


def load_binary_mesh_archive(
    export_dir: Path,
    parts: list[dict],
    *,
    auto_build_cache: bool = True,
    cache_dir: Path | None = None,
) -> dict[str, np.ndarray] | None:
    """Load (or lazily build) a compact binary `meshes_bin.npz` archive with mtime validation and atomic writes."""
    required_keys = [
        f"{p.get('bin_key') or Path(p['file']).stem}__v"
        for p in parts
        if p.get('bin_key') or p.get('file')
    ]
    search_paths = [export_dir / 'meshes_bin.npz']
    if cache_dir is not None and Path(cache_dir).resolve() != export_dir.resolve():
        search_paths.append(Path(cache_dir) / 'meshes_bin.npz')

    for candidate in search_paths:
        if _is_archive_fresh(candidate, export_dir, parts):
            try:
                with np.load(candidate, allow_pickle=False) as z:
                    file_set = set(z.files)
                    if all(k in file_set for k in required_keys):
                        return {k: z[k] for k in z.files}
            except Exception:
                continue

    if not auto_build_cache:
        return None
    mesh_dir = export_dir / 'meshes'
    if not mesh_dir.is_dir():
        return None
    arrays: dict[str, np.ndarray] = {}
    for p in parts:
        fname = p.get('file')
        if not fname:
            continue
        stem = p.get('bin_key') or Path(fname).stem
        if f'{stem}__v' in arrays:
            continue
        obj_path = mesh_dir / fname
        if not obj_path.is_file():
            continue
        verts, uvs, norms, faces = read_obj(obj_path)
        arrays[f'{stem}__v'] = verts
        if uvs is not None:
            arrays[f'{stem}__vt'] = uvs
        if norms is not None:
            arrays[f'{stem}__vn'] = norms
        arrays[f'{stem}__f'] = faces
    if not arrays:
        return None
    target_dir = Path(cache_dir) if cache_dir is not None else export_dir
    target_npz = target_dir / 'meshes_bin.npz'
    tmp = target_dir / f'.meshes_bin.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp.npz'
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        np.savez(tmp, **arrays)
        os.replace(tmp, target_npz)
    except OSError:
        pass
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return arrays


def read_part_mesh(export_dir: Path, part: dict, bin_archive: dict[str, np.ndarray] | None = None):
    """Read (verts, uvs, norms, faces) from binary archive when available, else ASCII OBJ."""
    fname = part.get('file')
    stem = part.get('bin_key') or (Path(fname).stem if fname else None)
    if stem and bin_archive is not None and f'{stem}__v' in bin_archive:
        verts = bin_archive[f'{stem}__v']
        uvs = bin_archive[f'{stem}__vt'] if f'{stem}__vt' in bin_archive else None
        norms = bin_archive[f'{stem}__vn'] if f'{stem}__vn' in bin_archive else None
        faces = bin_archive[f'{stem}__f']
        return verts, uvs, norms, faces
    if fname:
        return read_obj(export_dir / 'meshes' / fname)
    raise FileNotFoundError(f'Mesh part missing both binary archive key {stem!r} and OBJ file in {export_dir}')


def _sample_disjoint_band(rng: np.random.Generator, lo_out: float, lo_in: float, hi_in: float, hi_out: float) -> float:
    """Sample from [lo_out, lo_in] U [hi_in, hi_out] with equal branch probability."""
    if float(rng.random()) < 0.5:
        return float(rng.uniform(lo_out, lo_in))
    return float(rng.uniform(hi_in, hi_out))


def sample_appearance_randomization(seed: int | None, split: str = 'train') -> dict:
    """Deterministic lighting, material tint, roughness, and exposure DR with strictly disjoint train/test bands."""
    if split not in ('train', 'test'):
        raise ValueError(f'Unsupported randomization split {split!r}; expected train or test')
    if seed is None:
        return {
            'enabled': False,
            'wall_tint': (1.0, 1.0, 1.0),
            'floor_tint': (1.0, 1.0, 1.0),
            'furn_rough_delta': 0.0,
            'light_intensity_scale': 1.0,
            'kelvin_offset': 0.0,
            'iso_scale': 1.0,
            'hdri_yaw_deg': 0.0,
        }
    salt = 104729 if split == 'train' else 999983
    rng = np.random.default_rng(int(seed) * 1009 + salt)
    if split == 'train':
        kelvin_offset = float(rng.uniform(-450.0, 450.0))
        hdri_yaw = float(rng.uniform(0.0, 180.0))
        wall_tint = tuple(float(x) for x in rng.uniform(0.94, 1.06, size=3))
        floor_tint = tuple(float(x) for x in rng.uniform(0.94, 1.06, size=3))
        furn_rough_delta = float(rng.uniform(-0.08, 0.08))
        light_scale = float(rng.uniform(0.90, 1.10))
        iso_scale = float(rng.uniform(0.92, 1.08))
    else:
        kelvin_offset = _sample_disjoint_band(rng, -1100.0, -550.0, 550.0, 1100.0)
        hdri_yaw = float(rng.uniform(180.0, 360.0))
        wall_tint = tuple(_sample_disjoint_band(rng, 0.84, 0.92, 1.08, 1.16) for _ in range(3))
        floor_tint = tuple(_sample_disjoint_band(rng, 0.84, 0.92, 1.08, 1.16) for _ in range(3))
        furn_rough_delta = _sample_disjoint_band(rng, -0.18, -0.10, 0.10, 0.18)
        light_scale = _sample_disjoint_band(rng, 0.76, 0.88, 1.12, 1.24)
        iso_scale = _sample_disjoint_band(rng, 0.82, 0.90, 1.10, 1.18)
    return {
        'enabled': True,
        'seed': int(seed),
        'split': split,
        'wall_tint': wall_tint,
        'floor_tint': floor_tint,
        'furn_rough_delta': furn_rough_delta,
        'light_intensity_scale': light_scale,
        'kelvin_offset': kelvin_offset,
        'iso_scale': iso_scale,
        'hdri_yaw_deg': hdri_yaw,
    }


def parse_wb_gains(spec: str | None) -> tuple[float, float, float]:
    """Parse and validate comma-separated RGB white-balance gains."""
    if spec is None or not str(spec).strip():
        return (1.0, 1.0, 1.0)
    parts = [x.strip() for x in str(spec).split(',')]
    if len(parts) != 3:
        raise ValueError(f'--wb-gains expects exactly 3 comma-separated floats (R,G,B), got {spec!r}')
    vals = tuple(float(x) for x in parts)
    if any((not math.isfinite(v)) or v <= 0.0 for v in vals):
        raise ValueError(f'--wb-gains values must be positive finite numbers, got {vals!r}')
    return vals


def apply_linear_white_balance(rgb8: np.ndarray, gains: tuple[float, float, float]) -> np.ndarray:
    """Apply post-tonemap white-balance gains in linearized sRGB space."""
    if gains == (1.0, 1.0, 1.0):
        return rgb8
    x = rgb8.astype(np.float32) / 255.0
    lin = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
    lin = np.clip(lin * np.asarray(gains, dtype=np.float32)[None, None, :], 0.0, 1.0)
    out = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * (lin ** (1.0 / 2.4)) - 0.055)
    return (out * 255.0 + 0.5).astype(np.uint8)


def compute_image_stats(arr: np.ndarray, *, camera: str, converged: bool, load_s: float) -> dict[str, Any]:
    """Compute luma and clipping statistics directly on the final output RGB array."""
    luma = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    return dict(
        camera=camera,
        shape=list(arr.shape),
        mean_luma=round(float(luma.mean()), 1),
        p95_luma=round(float(np.percentile(luma, 95)), 1),
        clip_hi_pct=round(float((luma >= 250).mean() * 100.0), 2),
        clip_lo_pct=round(float((luma <= 5).mean() * 100.0), 2),
        converged=bool(converged),
        load_s=round(float(load_s), 2),
    )


def estimate_house_albedo_luma(export_json: dict) -> float:
    """Triangle-weighted surface luminance of floors & walls for cross-house adaptive exposure."""
    num, den = 0.0, 0.0
    for part in export_json.get('parts', []):
        cols = set(part.get('collections') or [])
        if not (cols & {'01_Floors', '02_Walls_Lower'}):
            continue
        weight = float(max(part.get('triangles', 1), 1))
        m = part.get('material') or {}
        rgb = m.get('texture_mean') or m.get('rgba') or [0.5, 0.5, 0.5]
        luma = 0.299 * float(rgb[0]) + 0.587 * float(rgb[1]) + 0.114 * float(rgb[2])
        luma = max(0.08, min(0.92, luma))
        num += weight * luma
        den += weight
    return (num / den) if den > 0 else 0.45


def adaptive_iso_for_house(export_json: dict, base_iso: float = 280.0, target_albedo: float = 0.52) -> tuple[float, float]:
    """Map house wall/floor albedo to a bounded physical camera ISO so bright and dark homes stay well-exposed."""
    albedo = estimate_house_albedo_luma(export_json)
    iso = base_iso * ((target_albedo / max(albedo, 0.15)) ** 0.75)
    return float(np.clip(iso, 190.0, 420.0)), round(albedo, 3)


def _point_clear(px: float, py: float, pz: float, blockers: list, pad: float = 0.22) -> bool:
    for lo, hi in blockers:
        if lo[2] <= pz <= hi[2] + 0.15:
            if (lo[0] - pad) <= px <= (hi[0] + pad) and (lo[1] - pad) <= py <= (hi[1] + pad):
                return False
    return True


def _segment_hits_blocker(p0, p1, blockers: list, z_eval: float = 1.35):
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    best = None
    for lo, hi in blockers:
        if hi[2] < 0.95 or lo[2] > z_eval + 0.25:
            continue
        tmin, tmax = 0.0, 1.0
        for axis, (o, d) in enumerate(((p0[0], dx), (p0[1], dy))):
            if abs(d) < 1e-8:
                if o < lo[axis] or o > hi[axis]:
                    tmin = 2.0
                    break
            else:
                t1 = (lo[axis] - o) / d
                t2 = (hi[axis] - o) / d
                if t1 > t2:
                    t1, t2 = t2, t1
                tmin = max(tmin, t1)
                tmax = min(tmax, t2)
                if tmin > tmax:
                    break
        if tmin <= tmax and 0.05 < tmin < 0.92:
            if best is None or tmin < best:
                best = tmin
    return best


def collect_tall_blockers(export_json: dict) -> list[tuple[list[float], list[float]]]:
    """Bounding boxes of walls, doors, and tall furniture (>0.95 m) used to avoid blocked interior camera poses."""
    blockers = []
    for part in export_json.get('parts', []):
        cols = set(part.get('collections') or [])
        if '01_Floors' in cols or '07_Ceiling_TopPlate' in cols:
            continue
        lo, hi = part['lo'], part['hi']
        if hi[2] > 0.95 and lo[2] < 2.2:
            blockers.append((lo, hi))
    return blockers


def pick_best_room_camera(room: dict, blockers: list, z_eye: float = 1.48) -> tuple[list[float], list[float]]:
    """Select a clear corner/perimeter camera inside room bounds with unobstructed line-of-sight to room center."""
    x0, y0, x1, y1 = [float(v) for v in room['bounds']]
    cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    margin = min(0.42, 0.2 * min(abs(x1 - x0), abs(y1 - y0)))
    cands = [(float(sp[0]), float(sp[1])) for sp in (room.get('free_spots') or [])]
    xs = np.linspace(x0 + margin, x1 - margin, 5)
    ys = np.linspace(y0 + margin, y1 - margin, 5)
    for xv in xs:
        for yv in ys:
            if xv in (xs[0], xs[-1]) or yv in (ys[0], ys[-1]):
                cands.append((float(xv), float(yv)))

    best = None
    for px, py in cands:
        dist = math.hypot(px - cx, py - cy)
        if dist < 0.55:
            continue
        if not _point_clear(px, py, z_eye, blockers, pad=0.25):
            continue
        hit = _segment_hits_blocker((px, py), (cx, cy), blockers, z_eval=z_eye)
        score = (0.0 if hit is not None else 100.0) + min(dist, 4.2) - (0.0 if hit is None else (1.0 - hit) * 10.0)
        if best is None or score > best[0]:
            best = (score, px, py)

    if best is None:
        px, py = x0 + margin, y0 + margin
        if math.hypot(px - cx, py - cy) < 0.2:
            px = x1 - margin
        return [px, py, z_eye], [cx, cy, 0.92]
    _, px, py = best
    return [px, py, z_eye], [cx, cy, 0.92]


def default_room_cameras(
    manifest: dict | None,
    export_json: dict,
    *,
    width: int = 1280,
    height: int = 720,
    all_rooms: bool = False,
    views: list[str] | None = None,
) -> list[dict]:
    """Generate obstacle-cleared interior architectural cameras for a RoboHome scene."""
    rooms = normalize_rooms(manifest)
    blockers = collect_tall_blockers(export_json)
    cams = []

    if rooms and not all_rooms:
        by_type: dict[str, list[dict]] = {}
        for r in rooms:
            by_type.setdefault(r['type'], []).append(r)
        for rtype, tag in PRIMARY_ROOM_VIEWS:
            rlist = by_type.get(rtype)
            if not rlist:
                continue
            r = max(rlist, key=lambda x: x.get('area_m2', 0.0))
            pos, tgt = pick_best_room_camera(r, blockers, z_eye=1.48)
            cams.append(dict(name=tag, room_id=r['room_id'], pos=pos, target=tgt, fovy=58.0, width=width, height=height, znear=0.02))

    if rooms and (all_rooms or not cams):
        used = set()
        for r in rooms:
            safe = ''.join(ch if ch.isalnum() or ch == '_' else '_' for ch in r['room_id'])
            name = f'room_{safe}'
            if name in used:
                name = f'{name}_{len(used)}'
            used.add(name)
            pos, tgt = pick_best_room_camera(r, blockers, z_eye=1.48)
            cams.append(dict(name=name, room_id=r['room_id'], pos=pos, target=tgt, fovy=58.0, width=width, height=height, znear=0.02))

    if not cams:
        # Fallback when no manifest is provided: derive a whole-house interior diagonal view from mesh bounds.
        parts = export_json.get('parts') or []
        if parts:
            lo = np.min([p['lo'] for p in parts], axis=0)
            hi = np.max([p['hi'] for p in parts], axis=0)
            fake_room = dict(room_id='house', type='living_room', bounds=[float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])])
            pos, tgt = pick_best_room_camera(fake_room, blockers, z_eye=1.48)
            cams.append(dict(name='room_house', room_id='house', pos=pos, target=tgt, fovy=58.0, width=width, height=height, znear=0.02))

    if views:
        by_name = {c['name']: c for c in cams}
        missing = [v for v in views if v not in by_name]
        if missing:
            raise ValueError(f'Unknown OVRTX views {missing}; available: {sorted(by_name)}')
        cams = [by_name[v] for v in views]
    return cams


def _build_material_baseline(stage, cache, m, tex_dir: Path, png_cache: Path):
    from pxr import Gf, Sdf, UsdShade

    key = ('base', json.dumps([
        m.get('rgba'), m.get('diffuse_tint'), m.get('texture'),
        m.get('transmission'), m.get('roughness'), m.get('metallic'),
    ]))
    if key in cache:
        return cache[key]
    path = f'/World/Looks/m{len(cache):03d}'
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, path + '/surface')
    sh.CreateIdAttr('UsdPreviewSurface')
    sh.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(float(m.get('roughness', 0.6)))
    sh.CreateInput('metallic', Sdf.ValueTypeNames.Float).Set(float(m.get('metallic', 0.0)))
    glass = float(m.get('transmission', 0.0)) > 0.5
    tex_path = _ensure_png(tex_dir, png_cache, m.get('texture'))
    if glass:
        sh.CreateInput('opacity', Sdf.ValueTypeNames.Float).Set(0.2)
        sh.CreateInput('ior', Sdf.ValueTypeNames.Float).Set(1.45)
        sh.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.8, 0.9, 0.95))
    elif tex_path is not None:
        st = UsdShade.Shader.Define(stage, path + '/st')
        st.CreateIdAttr('UsdPrimvarReader_float2')
        st.CreateInput('varname', Sdf.ValueTypeNames.Token).Set('st')
        tx = UsdShade.Shader.Define(stage, path + '/diffuse')
        tx.CreateIdAttr('UsdUVTexture')
        tx.CreateInput('file', Sdf.ValueTypeNames.Asset).Set(str(tex_path))
        tx.CreateInput('sourceColorSpace', Sdf.ValueTypeNames.Token).Set('sRGB')
        tx.CreateInput('wrapS', Sdf.ValueTypeNames.Token).Set('repeat')
        tx.CreateInput('wrapT', Sdf.ValueTypeNames.Token).Set('repeat')
        dt = m.get('diffuse_tint')
        if dt is not None and len(dt) >= 3:
            tx.CreateInput('scale', Sdf.ValueTypeNames.Float4).Set(
                Gf.Vec4f(float(dt[0]), float(dt[1]), float(dt[2]), 1.0)
            )
        tx.CreateInput('st', Sdf.ValueTypeNames.Float2).ConnectToSource(st.ConnectableAPI(), 'result')
        tx.CreateOutput('rgb', Sdf.ValueTypeNames.Float3)
        sh.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).ConnectToSource(tx.ConnectableAPI(), 'rgb')
    else:
        rgba = m.get('rgba', [0.7, 0.7, 0.7, 1.0])
        sh.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(float(rgba[0]), float(rgba[1]), float(rgba[2])))
    mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), 'surface')
    cache[key] = mat
    return mat


def _build_material_omnipbr(stage, cache, m, tex_dir: Path, png_cache: Path, glass_kind: str = 'none', name_prefix: str = 'm'):
    from pxr import Gf, Sdf, UsdShade

    key = ('pbr', name_prefix, glass_kind, json.dumps([
        m.get('rgba'), m.get('diffuse_tint'), m.get('texture'), m.get('roughness_texture'),
        m.get('roughness_texture_influence'), m.get('normal_texture'),
        m.get('metallic_texture'), m.get('transmission'), m.get('roughness'), m.get('metallic'),
        m.get('emission'), m.get('emission_strength'), m.get('normal_strength'),
    ]))
    if key in cache:
        return cache[key]
    path = f'/World/Looks/{name_prefix}{len(cache):03d}'
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, path + '/Shader')
    use_glass = glass_kind in ('window', 'furniture')
    sh.SetSourceAsset(Sdf.AssetPath('OmniGlass.mdl' if use_glass else 'OmniPBR.mdl'), 'mdl')
    sh.SetSourceAssetSubIdentifier('OmniGlass' if use_glass else 'OmniPBR', 'mdl')
    sh.CreateImplementationSourceAttr(UsdShade.Tokens.sourceAsset)

    if glass_kind == 'window':
        sh.CreateInput('thin_walled', Sdf.ValueTypeNames.Bool).Set(True)
        sh.CreateInput('glass_ior', Sdf.ValueTypeNames.Float).Set(1.49)
        sh.CreateInput('glass_color', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.96, 0.99, 1.0))
        sh.CreateInput('frosting_roughness', Sdf.ValueTypeNames.Float).Set(0.01)
    elif glass_kind == 'furniture':
        sh.CreateInput('thin_walled', Sdf.ValueTypeNames.Bool).Set(False)
        sh.CreateInput('glass_ior', Sdf.ValueTypeNames.Float).Set(1.52)
        sh.CreateInput('glass_color', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.84, 0.92, 0.90))
        sh.CreateInput('frosting_roughness', Sdf.ValueTypeNames.Float).Set(0.05)
        sh.CreateInput('depth', Sdf.ValueTypeNames.Float).Set(0.015)
    else:
        rgba = m.get('rgba', [0.7, 0.7, 0.7, 1.0])
        dt = m.get('diffuse_tint', [1.0, 1.0, 1.0])
        diff_tex = _ensure_png(tex_dir, png_cache, m.get('texture'))
        if diff_tex is not None:
            inp = sh.CreateInput('diffuse_texture', Sdf.ValueTypeNames.Asset)
            inp.Set(str(diff_tex))
            inp.GetAttr().SetColorSpace('sRGB')
            sh.CreateInput('diffuse_tint', Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(float(dt[0]), float(dt[1]), float(dt[2]))
            )
        else:
            sh.CreateInput('diffuse_color_constant', Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(float(rgba[0]), float(rgba[1]), float(rgba[2]))
            )

        rough_val = float(m.get('roughness', 0.55))
        mname_low = (m.get('name') or '').lower()
        r_tex = _ensure_png(tex_dir, png_cache, m.get('roughness_texture'))
        if float(m.get('metallic', 0.0)) < 0.1 and r_tex is None:
            if any(k in mname_low for k in ('fabric', 'cloth', 'bed', 'sofa', 'rug', 'carpet', 'curtain', 'plaster', 'wall', 'ceiling', 'stucco')):
                rough_val = max(rough_val, 0.72)
            elif rough_val < 0.28:
                rough_val = 0.38
        sh.CreateInput('reflection_roughness_constant', Sdf.ValueTypeNames.Float).Set(rough_val)
        if r_tex is not None:
            rinp = sh.CreateInput('reflectionroughness_texture', Sdf.ValueTypeNames.Asset)
            rinp.Set(str(r_tex))
            rinp.GetAttr().SetColorSpace('raw')
            r_inf = float(m.get('roughness_texture_influence', 1.0))
            sh.CreateInput('reflection_roughness_texture_influence', Sdf.ValueTypeNames.Float).Set(r_inf)
        else:
            sh.CreateInput('reflection_roughness_texture_influence', Sdf.ValueTypeNames.Float).Set(0.0)

        metal_val = float(m.get('metallic', 0.0))
        sh.CreateInput('metallic_constant', Sdf.ValueTypeNames.Float).Set(metal_val)
        m_tex = _ensure_png(tex_dir, png_cache, m.get('metallic_texture'))
        if m_tex is not None:
            minp = sh.CreateInput('metallic_texture', Sdf.ValueTypeNames.Asset)
            minp.Set(str(m_tex))
            minp.GetAttr().SetColorSpace('raw')
            sh.CreateInput('metallic_texture_influence', Sdf.ValueTypeNames.Float).Set(1.0)

        n_tex = _ensure_png(tex_dir, png_cache, m.get('normal_texture'))
        if n_tex is not None:
            ninp = sh.CreateInput('normalmap_texture', Sdf.ValueTypeNames.Asset)
            ninp.Set(str(n_tex))
            ninp.GetAttr().SetColorSpace('raw')
            sh.CreateInput('bump_factor', Sdf.ValueTypeNames.Float).Set(float(min(m.get('normal_strength', 1.0), 1.2)))
            sh.CreateInput('flip_tangent_v', Sdf.ValueTypeNames.Bool).Set(False)

        emit_s = float(m.get('emission_strength', 0.0))
        if emit_s > 0.01:
            ec = m.get('emission', [1.0, 0.95, 0.85])
            sh.CreateInput('enable_emission', Sdf.ValueTypeNames.Bool).Set(True)
            sh.CreateInput('emissive_color', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(float(ec[0]), float(ec[1]), float(ec[2])))
            sh.CreateInput('emissive_intensity', Sdf.ValueTypeNames.Float).Set(float(min(emit_s * 400.0, 1500.0)))

    mat.CreateSurfaceOutput('mdl').ConnectToSource(sh.ConnectableAPI(), 'out')
    mat.CreateDisplacementOutput('mdl').ConnectToSource(sh.ConnectableAPI(), 'out')
    mat.CreateVolumeOutput('mdl').ConnectToSource(sh.ConnectableAPI(), 'out')
    cache[key] = mat
    return mat


def _sanitize_flat_face_normals(
    V: np.ndarray,
    VN: np.ndarray,
    F: np.ndarray,
    *,
    min_area: float = 0.01,
    min_edge: float = 0.15,
) -> tuple[np.ndarray, str]:
    """Snap mild bevel-bleed vertex normals on large horizontal planar faces to exact geometric normals.

    Restricting to strictly horizontal triangles (`|fn_z| > 0.995`) with mild bevel tilt
    (`0.90 < dot(vn, fn) < 0.9995`) prevents OVRTX PathTracing's smooth-normal shadow-terminator
    offset on low-poly beveled countertops/tabletops while leaving curved/cylindrical furniture untouched.
    """
    if len(F) == 0 or len(VN) != len(V):
        return VN, 'vertex'
    v0 = V[F[:, 0]]
    v1 = V[F[:, 1]]
    v2 = V[F[:, 2]]
    e01 = v1 - v0
    e12 = v2 - v1
    e20 = v0 - v2
    fn = np.cross(e01, v2 - v0)
    area2 = np.linalg.norm(fn, axis=1)
    max_e = np.maximum(
        np.maximum(np.linalg.norm(e01, axis=1), np.linalg.norm(e12, axis=1)),
        np.linalg.norm(e20, axis=1),
    )
    large = (area2 > (2.0 * min_area)) & (max_e > min_edge)
    if not np.any(large):
        return VN, 'vertex'
    fn_u = np.divide(fn, np.maximum(area2[:, None], 1e-12))
    horiz = large & (np.abs(fn_u[:, 2]) > 0.995)
    if not np.any(horiz):
        return VN, 'vertex'
    n0, n1, n2 = VN[F[:, 0]], VN[F[:, 1]], VN[F[:, 2]]
    min_dot = np.minimum(
        np.minimum(np.sum(n0 * fn_u, axis=1), np.sum(n1 * fn_u, axis=1)),
        np.sum(n2 * fn_u, axis=1),
    )
    tilted = horiz & (min_dot > 0.90) & (min_dot < 0.9995)
    if not np.any(tilted):
        return VN, 'vertex'
    fv_n = VN[F].astype(np.float32, copy=True)
    fv_n[tilted] = fn_u[tilted, None, :].astype(np.float32)
    return fv_n.reshape(-1, 3), 'faceVarying'


def _basis_transform(direction, pos=(0.0, 0.0, 0.0)):
    from pxr import Gf

    d = np.asarray(direction, float)
    d /= max(np.linalg.norm(d), 1e-6)
    z_axis = -d
    up = np.array([0.0, 0.0, 1.0]) if abs(z_axis[2]) < 0.95 else np.array([1.0, 0.0, 0.0])
    x_axis = np.cross(up, z_axis)
    x_axis /= np.linalg.norm(x_axis)
    y_axis = np.cross(z_axis, x_axis)
    return Gf.Matrix4d(
        x_axis[0], x_axis[1], x_axis[2], 0.0,
        y_axis[0], y_axis[1], y_axis[2], 0.0,
        z_axis[0], z_axis[1], z_axis[2], 0.0,
        float(pos[0]), float(pos[1]), float(pos[2]), 1.0,
    )


def _apply_rtx_settings(
    prim,
    *,
    mode: str,
    spp: int,
    opt_pbr: bool,
    bright_preset: bool = False,
    cinematic_preset: bool = False,
    has_dielectrics: bool = False,
) -> None:
    from pxr import Sdf

    prim.SetMetadata('apiSchemas', Sdf.TokenListOp.CreateExplicit([
        'OmniRtxSettingsCommonAPI_1',
        'OmniRtxSettingsPtAPI_1',
        'OmniRtxSettingsRtAPI_1',
        'OmniRtxPostTonemapAPI_1',
    ]))
    prim.CreateAttribute('omni:rtx:rendermode', Sdf.ValueTypeNames.Token).Set(mode)
    prim.CreateAttribute('omni:rtx:pt:samplesPerPixel', Sdf.ValueTypeNames.UInt).Set(int(spp))
    prim.CreateAttribute('omni:rtx:pt:denoising:enabled', Sdf.ValueTypeNames.Bool).Set(bool(opt_pbr))
    if opt_pbr and bright_preset:
        max_bounces, extra_bounces = 12, 12
    elif opt_pbr and cinematic_preset:
        max_bounces, extra_bounces = 10, 12
    elif opt_pbr:
        max_bounces = 8
        extra_bounces = 10 if has_dielectrics else 6
    else:
        max_bounces, extra_bounces = 5, 2
    prim.CreateAttribute('omni:rtx:pt:limits:maxBounces', Sdf.ValueTypeNames.UInt).Set(max_bounces)
    prim.CreateAttribute('omni:rtx:pt:limits:extraSpecularAndTransmissiveBounces', Sdf.ValueTypeNames.UInt).Set(extra_bounces)
    prim.CreateAttribute('omni:rtx:post:tonemap:operator', Sdf.ValueTypeNames.Token).Set(
        'acesApproximation' if opt_pbr else 'linear'
    )


def _auto_generate_scene_clutter(
    export_dir: Path,
    E: dict,
    manifest: dict,
    bin_archive: dict[str, np.ndarray] | None,
    *,
    seed: int = 7,
    max_per_surface: int = 5,
) -> list[dict[str, Any]]:
    """Compute validated support surfaces and collision-free tabletop clutter directly from an export."""
    from export_sim_usd import ARCH_COLLECTIONS, extract_support_surfaces_and_rois
    from populate_clutter import populate_support_surfaces

    ent_cat_map: dict[str, tuple[str, str]] = {}
    for row in manifest.get('entities', []):
        if isinstance(row, dict) and row.get('entity_id'):
            ent_cat_map[str(row['entity_id'])] = (str(row.get('category', '')), str(row.get('room_id', '')))

    by_ent: dict[str, list[dict[str, Any]]] = {}
    arch_boxes: list[dict[str, Any]] = []
    for p in E.get('parts', []):
        cols = set(p.get('collections') or [])
        if '07_Ceiling_TopPlate' in cols:
            continue
        obj = str(p.get('object') or '')
        if (cols & ARCH_COLLECTIONS) or obj.startswith('door_frame__'):
            if '02_Walls_Lower' in cols and p.get('lo') and p.get('hi'):
                arch_boxes.append({'kind': 'wall', 'lo': p['lo'], 'hi': p['hi']})
            continue
        eid = str(p.get('entity') or '')
        if not eid:
            continue
        by_ent.setdefault(eid, []).append(p)

    entities: list[dict[str, Any]] = []
    geom: dict[str, tuple[np.ndarray, np.ndarray | None]] = {}
    for eid, plist in sorted(by_ent.items()):
        cat, room_id = ent_cat_map.get(eid, (str(plist[0].get('object', '')), ''))
        all_v, all_f = [], []
        v_off = 0
        for p in plist:
            V, _, _, F = read_part_mesh(export_dir, p, bin_archive=bin_archive)
            if len(V) > 0:
                all_v.append(V)
                if F is not None and len(F) > 0:
                    all_f.append(np.asarray(F, dtype=np.int64) + v_off)
                v_off += len(V)
        if not all_v:
            continue
        verts = np.vstack(all_v)
        faces = np.vstack(all_f) if all_f else None
        lo, hi = verts.min(0).tolist(), verts.max(0).tolist()
        entities.append({'entity_id': eid, 'category': cat, 'room_id': room_id, 'is_arch': False, 'lo': lo, 'hi': hi})
        geom[eid] = (verts, faces)

    surfaces, _ = extract_support_surfaces_and_rois(entities, entity_geometry=geom)
    return populate_support_surfaces(
        surfaces,
        scene_entities=entities,
        arch_colliders=arch_boxes,
        seed=seed,
        max_per_surface=max_per_surface,
    )


def default_clutter_closeup_cameras(
    clutter_items: list[dict[str, Any]],
    *,
    width: int = 1280,
    height: int = 720,
    max_views: int = 4,
    rooms: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build hero tabletop close-up cameras aimed at populated clutter clusters, staying inside room bounds."""
    by_surf: dict[str, list[dict[str, Any]]] = {}
    for item in clutter_items:
        sid = str(item.get('surface_entity_id') or '')
        if sid:
            by_surf.setdefault(sid, []).append(item)

    room_bounds: dict[str, tuple[float, float, float, float]] = {}
    for r in rooms or []:
        b = r.get('bounds')
        if b and len(b) == 4:
            x0, y0, x1, y1 = [float(v) for v in b]
            rb = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            for key in (r.get('id'), r.get('name')):
                if key:
                    room_bounds[str(key)] = rb

    def _find_room_box(rid: str, tx: float, ty: float) -> tuple[float, float, float, float] | None:
        if rid and rid in room_bounds:
            return room_bounds[rid]
        for rb in room_bounds.values():
            if rb[0] <= tx <= rb[2] and rb[1] <= ty <= rb[3]:
                return rb
        return None

    # Prioritize dining_table, kitchen_counter, coffee_table, desk/work_surface
    def _rank(kv):
        sid, items = kv
        low = sid.lower()
        prio = 0 if 'dining' in low else (1 if 'kitchen' in low else (2 if 'coffee' in low else (3 if 'work' in low or 'desk' in low else 4)))
        return (prio, -len(items), sid)

    az_candidates = ((0.72, -0.58), (-0.72, -0.58), (-0.72, 0.58), (0.72, 0.58))
    cams: list[dict[str, Any]] = []
    for sid, items in sorted(by_surf.items(), key=_rank)[:max_views]:
        pts = np.asarray([it['pos_m'] for it in items], dtype=np.float64)
        tgt = pts.mean(axis=0)
        span = float(np.linalg.norm(pts.max(axis=0)[:2] - pts.min(axis=0)[:2]))
        dist = max(0.68, min(1.25, 0.55 + 0.65 * span))
        rb = _find_room_box(str(items[0].get('room_id') or ''), float(tgt[0]), float(tgt[1]))
        best_pos = tgt + np.array([0.72 * dist, -0.58 * dist, 0.42 * dist], dtype=np.float64)
        if rb is not None:
            best_margin = -1e9
            for dx_f, dy_f in az_candidates:
                cand = tgt + np.array([dx_f * dist, dy_f * dist, 0.42 * dist], dtype=np.float64)
                margin = min(cand[0] - rb[0], rb[2] - cand[0], cand[1] - rb[1], rb[3] - cand[1])
                if margin > best_margin:
                    best_margin = margin
                    best_pos = cand
            # Clamp inside room with 0.18 m wall clearance if all corners were tight
            best_pos[0] = float(np.clip(best_pos[0], rb[0] + 0.18, rb[2] - 0.18))
            best_pos[1] = float(np.clip(best_pos[1], rb[1] + 0.18, rb[3] - 0.18))
        safe = ''.join(ch if ch.isalnum() or ch == '_' else '_' for ch in sid)
        cams.append(dict(
            name=f'closeup_{safe}',
            pos=[round(float(x), 4) for x in best_pos],
            target=[round(float(x), 4) for x in tgt],
            up=[0.0, 0.0, 1.0],
            fovy=40.0,
            width=int(width),
            height=int(height),
        ))
    return cams


def _compute_door_repose_map(
    export_dir: Path,
    E: dict,
    manifest: dict,
    bin_archive: dict[str, np.ndarray] | None,
    target_open_deg: float,
) -> dict[str, tuple[float, float, float]]:
    """Map door-leaf part object names to (hinge_x, hinge_y, delta_rot_rad) to pose 90°-open leaves ajar."""
    from export_sim_usd import _extract_real_doors

    parts = E.get('parts', [])
    arts, _ = _extract_real_doors(parts, export_dir, bin_archive)
    if not arts:
        return {}
    fp_doors = {
        str(d.get('door_id') or ''): d
        for d in manifest.get('floor_plan', {}).get('doors', [])
        if isinstance(d, dict) and d.get('door_id')
    }
    clamped_deg = float(np.clip(target_open_deg, 0.0, 90.0))
    if abs(clamped_deg - 90.0) < 0.25:
        return {}

    door_rot: dict[str, tuple[float, float, float]] = {}
    for art in arts:
        did = str(art.get('door_id') or '')
        fp_d = fp_doors.get(did)
        if not fp_d:
            continue
        ax, ay = float(art['anchor_xyz_m'][0]), float(art['anchor_xyz_m'][1])
        lx, ly = float(art['leaf_center_xyz_m'][0]), float(art['leaf_center_xyz_m'][1])
        ox, oy = lx - ax, ly - ay
        olen = math.hypot(ox, oy)
        if olen < 1e-4:
            continue
        ox /= olen
        oy /= olen

        ori = str(fp_d.get('wall_orientation', '')).upper()
        iv = fp_d.get('door_interval_m')
        if not iv or len(iv) != 2:
            continue
        mid_iv = 0.5 * (float(iv[0]) + float(iv[1]))
        if ori == 'H':
            cx, cy = (1.0 if mid_iv >= ax else -1.0), 0.0
        elif ori == 'V':
            cx, cy = 0.0, (1.0 if mid_iv >= ay else -1.0)
        else:
            continue
        # Signed angle from 90°-open leaf vector toward closed doorway axis
        delta_full = math.atan2(ox * cy - oy * cx, ox * cx + oy * cy)
        rot_rad = delta_full * (1.0 - clamped_deg / 90.0)
        door_rot[did] = (ax, ay, rot_rad)

    obj_map: dict[str, tuple[float, float, float]] = {}
    for p in parts:
        obj = str(p.get('object') or '')
        for did, tf in door_rot.items():
            if (
                obj == f'door_leaf__{did}'
                or obj.startswith(f'door_leaf_detail__{did}')
                or obj.startswith(f'door_handle__{did}')
                or obj.startswith(f'door_leaf_hinge_strap__{did}')
            ):
                obj_map[obj] = tf
                break
    return obj_map


def _rotate_xy_about(
    V: np.ndarray,
    VN: np.ndarray | None,
    ax: float,
    ay: float,
    angle_rad: float,
) -> tuple[np.ndarray, np.ndarray | None]:
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    v_out = np.asarray(V, dtype=np.float32).copy()
    dx = v_out[:, 0] - ax
    dy = v_out[:, 1] - ay
    v_out[:, 0] = ax + c * dx - s * dy
    v_out[:, 1] = ay + s * dx + c * dy
    if VN is None:
        return v_out, None
    n_out = np.asarray(VN, dtype=np.float32).copy()
    nx, ny = n_out[:, 0].copy(), n_out[:, 1].copy()
    n_out[:, 0] = c * nx - s * ny
    n_out[:, 1] = s * nx + c * ny
    return v_out, n_out


def _author_door_frames(
    stage,
    E: dict,
    manifest: dict,
    *,
    mat_cache: dict,
    tex_dir: Path,
    png_cache: Path,
    opt_pbr: bool,
) -> int:
    """Author crisp wood-trim door jamb & header casings on doorways lacking explicit door_frame__* geometry."""
    from pxr import Sdf, UsdGeom, UsdShade, Vt
    from procedural_assets import beveled_box

    fp = manifest.get('floor_plan') or {}
    doors = fp.get('doors') or []
    if not doors:
        return 0
    existing_frames = {
        str(p.get('object') or '')
        for p in E.get('parts', [])
        if str(p.get('object') or '').startswith('door_frame__')
    }
    wall_t = float(fp.get('wall_thickness_m', 0.20))
    trim_d = wall_t + 0.022
    trim_w = 0.042

    frame_m = {'name': 'door_frame_walnut', 'rgba': [0.24, 0.15, 0.09, 1.0], 'roughness': 0.46, 'metallic': 0.0}
    mat = (
        _build_material_omnipbr(stage, mat_cache, frame_m, tex_dir, png_cache)
        if opt_pbr else _build_material_baseline(stage, mat_cache, frame_m, tex_dir, png_cache)
    )
    UsdGeom.Xform.Define(stage, '/World/DoorFrames')
    added = 0
    for didx, d in enumerate(doors):
        did = str(d.get('door_id') or f'door_{didx}')
        if any(f.startswith(f'door_frame__{did}') for f in existing_frames):
            continue
        ori = str(d.get('wall_orientation', '')).upper()
        iv = d.get('door_interval_m')
        if ori not in ('H', 'V') or not iv or len(iv) != 2:
            continue
        lo_m, hi_m = float(iv[0]), float(iv[1])
        w_line = float(d.get('wall_line_m', 0.0))
        h_open = float(d.get('opening_height_m', d.get('door_height_m', 2.4)))
        safe_id = ''.join(ch if ch.isalnum() or ch == '_' else '_' for ch in did)

        if ori == 'H':
            pieces = [
                ('jamb_lo', beveled_box(trim_w, trim_d, h_open, bevel=0.004, center_xy=(lo_m + 0.5 * trim_w, w_line), z_base=0.0)),
                ('jamb_hi', beveled_box(trim_w, trim_d, h_open, bevel=0.004, center_xy=(hi_m - 0.5 * trim_w, w_line), z_base=0.0)),
                ('header', beveled_box((hi_m - lo_m) + 0.02, trim_d, trim_w, bevel=0.004, center_xy=(0.5 * (lo_m + hi_m), w_line), z_base=h_open - 0.5 * trim_w)),
            ]
        else:
            pieces = [
                ('jamb_lo', beveled_box(trim_d, trim_w, h_open, bevel=0.004, center_xy=(w_line, lo_m + 0.5 * trim_w), z_base=0.0)),
                ('jamb_hi', beveled_box(trim_d, trim_w, h_open, bevel=0.004, center_xy=(w_line, hi_m - 0.5 * trim_w), z_base=0.0)),
                ('header', beveled_box(trim_d, (hi_m - lo_m) + 0.02, trim_w, bevel=0.004, center_xy=(w_line, 0.5 * (lo_m + hi_m)), z_base=h_open - 0.5 * trim_w)),
            ]
        for pname, (v, n, uv, f) in pieces:
            mp = UsdGeom.Mesh.Define(stage, f'/World/DoorFrames/{safe_id}_{pname}')
            mp.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(v, np.float32)))
            mp.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(f), 3, np.int32)))
            mp.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.ascontiguousarray(f, np.int32).reshape(-1)))
            mp.CreateSubdivisionSchemeAttr('none')
            mp.CreateDoubleSidedAttr(True)
            mp.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(n, np.float32)))
            mp.SetNormalsInterpolation('vertex')
            UsdGeom.PrimvarsAPI(mp).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, 'vertex').Set(
                Vt.Vec2fArray.FromNumpy(np.ascontiguousarray(uv, np.float32))
            )
            UsdShade.MaterialBindingAPI.Apply(mp.GetPrim()).Bind(mat)
        added += 1
    return added


def _author_procedural_curtains(
    stage,
    E: dict,
    manifest: dict,
    *,
    mdl_dir: Path,
    tex_dir: Path,
    opt_pbr: bool,
    seed: int = 7,
) -> int:
    """Author procedural pleated curtains & rods onto living/bedroom/dining windows with furniture-safe drop."""
    from pxr import UsdGeom
    from procedural_assets import author_procedural_asset_in_stage, build_procedural_curtain_pair

    fp = manifest.get('floor_plan') or {}
    windows = fp.get('windows') or []
    if not windows:
        return 0
    wall_t = float(fp.get('wall_thickness_m', 0.20))
    wall_h = float(fp.get('wall_height_m', 3.0))

    # Collect non-arch furniture AABBs so curtains stop cleanly above any bed/cabinet sitting under a window
    furn_boxes: list[tuple[float, float, float, float, float, float]] = []
    for p in E.get('parts', []):
        if p.get('entity') and p.get('lo') and p.get('hi'):
            lo, hi = p['lo'], p['hi']
            furn_boxes.append((float(lo[0]), float(lo[1]), float(lo[2]), float(hi[0]), float(hi[1]), float(hi[2])))

    skip_types = {'kitchen', 'bathroom', 'bath', 'toilet', 'laundry', 'balcony', 'storage'}
    UsdGeom.Xform.Define(stage, '/World/Curtains')
    added = 0
    for widx, win in enumerate(windows):
        rtype = str(win.get('room_type') or win.get('room_id') or '').lower()
        if any(st in rtype for st in skip_types):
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
        half_t = 0.5 * wall_t

        # Local curtain frame: X along window, +Y pointing INTO room, Z upward from hem
        if ori == 'H':
            inward_y = 1.0 if side == 'S' else -1.0
            px, py = mid_m, w_line + inward_y * (half_t + 0.008)
            yaw = 0.0 if inward_y > 0 else math.pi
            check_lo_x, check_hi_x = lo_m - 0.16, hi_m + 0.16
            check_lo_y = min(py, py + inward_y * 0.16)
            check_hi_y = max(py, py + inward_y * 0.16)
        else:
            inward_x = 1.0 if side == 'W' else -1.0
            px, py = w_line + inward_x * (half_t + 0.008), mid_m
            # Local +Y rotated by yaw=-pi/2 -> +X; rotated by yaw=+pi/2 -> -X
            yaw = -0.5 * math.pi if inward_x > 0 else 0.5 * math.pi
            check_lo_x = min(px, px + inward_x * 0.16)
            check_hi_x = max(px, px + inward_x * 0.16)
            check_lo_y, check_hi_y = lo_m - 0.16, hi_m + 0.16

        # Floor-length if clear below sill; stop safely above any furniture sitting under the window
        z_bot = 0.04
        for fx0, fy0, fz0, fx1, fy1, fz1 in furn_boxes:
            if fx1 > check_lo_x and fx0 < check_hi_x and fy1 > check_lo_y and fy0 < check_hi_y and fz1 > 0.08:
                if fz1 < head_h - 0.35:
                    z_bot = max(z_bot, min(sill_h + 0.02, fz1 + 0.03))
        z_top = min(wall_h - 0.08, head_h + 0.12)
        curt_h = max(0.60, z_top - z_bot)

        asset = build_procedural_curtain_pair(
            window_width_m=win_w,
            curtain_height_m=curt_h,
            seed=int(seed) * 19 + widx,
            rod_overhang_m=0.14,
            panel_coverage=0.25,
            include_sheer=True,
        )
        wid = ''.join(ch if ch.isalnum() or ch == '_' else '_' for ch in str(win.get('window_id', f'win_{widx}')))
        author_procedural_asset_in_stage(
            stage,
            f'/World/Curtains/{wid}',
            asset,
            pos_xyz=(px, py, z_bot),
            yaw_rad=yaw,
            mdl_dir=mdl_dir,
            tex_dir=tex_dir,
            looks_prefix='/World/Looks/Curtains',
            opt_pbr=opt_pbr,
            add_physics=False,
        )
        added += 1
    return added


def _apply_camera_exposure(cam_prim, *, iso: float, fstop: float, shutter: float) -> None:
    from pxr import Sdf

    cam_prim.SetMetadata('apiSchemas', Sdf.TokenListOp.CreateExplicit([
        'OmniRtxCameraAutoExposureAPI_1',
        'OmniRtxCameraExposureAPI_1',
    ]))
    cam_prim.CreateAttribute('omni:rtx:autoExposure:enabled', Sdf.ValueTypeNames.Bool).Set(False)
    cam_prim.CreateAttribute('exposure:iso', Sdf.ValueTypeNames.Float).Set(float(iso))
    cam_prim.CreateAttribute('exposure:fStop', Sdf.ValueTypeNames.Float).Set(float(fstop))
    cam_prim.CreateAttribute('exposure:time', Sdf.ValueTypeNames.Float).Set(float(shutter))


def build_wholehome_stage(
    export_dir: Path,
    manifest_path: Path | None,
    out_usd: Path,
    *,
    cameras: list[dict] | None = None,
    preset: str = 'opt_pbr',
    mode: str = 'PathTracing',
    spp: int = 64,
    iso: float = 280.0,
    fstop: float = 2.8,
    shutter: float = 1.0 / 60.0,
    auto_iso: bool = True,
    include_ceiling: bool = True,
    hdri_path: str | Path | None = None,
    hidden_entities: set[str] | None = None,
    randomize_seed: int | None = None,
    randomize_split: str = 'train',
    auto_build_bin_cache: bool = True,
    share_export_cache: bool = False,
    clutter_items: list[dict[str, Any]] | None = None,
    auto_clutter: bool = False,
    clutter_seed: int = 7,
    clutter_max_per_surface: int = 5,
    practical_lamps: bool | None = None,
    dof_fstop: float | None = None,
    auto_curtains: bool | None = None,
    door_open_deg: float | None = None,
    door_frames: bool | None = None,
):
    """Build a USD stage for a whole RoboHome scene with OmniPBR/OmniGlass/custom MDL materials and physical lighting."""
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, Vt

    if preset not in ('opt_pbr', 'opt_pbr_bright', 'opt_pbr_cinematic', 'baseline'):
        raise ValueError(f'Unsupported preset {preset!r}; expected opt_pbr, opt_pbr_bright, opt_pbr_cinematic, or baseline')

    E = load_export_json(export_dir)
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8')) if manifest_path and Path(manifest_path).is_file() else {}
    rooms = normalize_rooms(manifest)
    tex_dir = export_dir / 'textures'
    png_cache = (
        (export_dir / '_png_textures')
        if (share_export_cache and os.access(export_dir, os.W_OK))
        else (out_usd.parent / '_png_textures')
    )
    opt_pbr = preset in ('opt_pbr', 'opt_pbr_bright', 'opt_pbr_cinematic')
    bright_preset = preset == 'opt_pbr_bright'
    cinematic_preset = preset == 'opt_pbr_cinematic'
    use_practical_lamps = cinematic_preset if practical_lamps is None else bool(practical_lamps)
    use_curtains = cinematic_preset if auto_curtains is None else bool(auto_curtains)
    use_door_frames = cinematic_preset if door_frames is None else bool(door_frames)
    eff_door_open_deg = (35.0 if cinematic_preset else None) if door_open_deg is None else float(door_open_deg)
    hidden = set(hidden_entities or ())
    rand = sample_appearance_randomization(randomize_seed, split=randomize_split)

    eff_iso = float(iso)
    house_albedo = estimate_house_albedo_luma(E)
    if opt_pbr and auto_iso:
        eff_iso, house_albedo = adaptive_iso_for_house(E, base_iso=iso)
    if rand['enabled']:
        eff_iso = float(np.clip(eff_iso * rand['iso_scale'], 170.0, 460.0))

    bin_cache_dir = export_dir if (share_export_cache and os.access(export_dir, os.W_OK)) else out_usd.parent
    bin_archive = load_binary_mesh_archive(
        export_dir,
        E.get('parts', []),
        auto_build_cache=auto_build_bin_cache,
        cache_dir=bin_cache_dir,
    )
    door_repose_map = (
        _compute_door_repose_map(export_dir, E, manifest, bin_archive, eff_door_open_deg)
        if eff_door_open_deg is not None else {}
    )

    out_usd.parent.mkdir(parents=True, exist_ok=True)
    stage = Usd.Stage.CreateNew(str(out_usd))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    world = UsdGeom.Xform.Define(stage, '/World')
    stage.SetDefaultPrim(world.GetPrim())
    UsdGeom.Scope.Define(stage, '/World/Looks')
    UsdGeom.Xform.Define(stage, '/World/Home')

    mat_cache: dict = {}
    n_mesh = 0
    for i, part in enumerate(E.get('parts', [])):
        cols = set(part.get('collections') or [])
        if (not include_ceiling or not opt_pbr) and '07_Ceiling_TopPlate' in cols:
            continue
        if part.get('entity') in hidden:
            continue
        m = dict(part['material'])
        if cinematic_preset and m.get('texture') and not m.get('metallic_texture'):
            # Fix glTF 2.0 default (metallicFactor=1, roughnessFactor=1) BEFORE DR clips roughness
            if float(m.get('metallic', 0.0)) >= 0.99 and float(m.get('roughness', 0.0)) >= 0.99:
                m['metallic'] = 0.0
                m['roughness'] = 0.52
        if rand['enabled']:
            if '02_Walls_Lower' in cols:
                wt = rand['wall_tint']
                m['diffuse_tint'] = [float(np.clip(x, 0.5, 1.5)) for x in wt]
                c = m.get('rgba', [0.7, 0.7, 0.7, 1.0])
                m['rgba'] = [float(np.clip(c[j] * wt[j], 0.02, 0.98)) for j in range(3)] + [float(c[3] if len(c) > 3 else 1.0)]
            elif '01_Floors' in cols:
                ft = rand['floor_tint']
                m['diffuse_tint'] = [float(np.clip(x, 0.5, 1.5)) for x in ft]
                c = m.get('rgba', [0.6, 0.6, 0.6, 1.0])
                m['rgba'] = [float(np.clip(c[j] * ft[j], 0.02, 0.98)) for j in range(3)] + [float(c[3] if len(c) > 3 else 1.0)]
            else:
                m['roughness'] = float(np.clip(float(m.get('roughness', 0.55)) + rand['furn_rough_delta'], 0.08, 0.96))
                if m.get('roughness_texture'):
                    m['roughness_texture_influence'] = 0.70
        V, VT, VN, F = read_part_mesh(export_dir, part, bin_archive=bin_archive)
        if len(V) == 0 or len(F) == 0:
            continue
        p_obj = str(part.get('object') or '')
        if p_obj in door_repose_map:
            ax, ay, rot_rad = door_repose_map[p_obj]
            V, VN = _rotate_xy_about(V, VN, ax, ay, rot_rad)
        is_win_glass = '06_Windows' in cols and (
            float(m.get('transmission', 0.0)) > 0.5
            or 'glass' in (part.get('object', '').lower() + ' ' + (m.get('name') or '').lower())
        )
        is_furn_glass = (not is_win_glass) and float(m.get('transmission', 0.0)) > 0.5
        glass_kind = 'window' if is_win_glass else ('furniture' if is_furn_glass else 'none')
        if opt_pbr:
            mat = _build_material_omnipbr(stage, mat_cache, m, tex_dir, png_cache, glass_kind=glass_kind)
        else:
            mat = _build_material_baseline(stage, mat_cache, m, tex_dir, png_cache)

        mp = UsdGeom.Mesh.Define(stage, f'/World/Home/p{i:04d}')
        mp.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(V, np.float32)))
        mp.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(F), 3, np.int32)))
        mp.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.ascontiguousarray(F, np.int32).reshape(-1)))
        mp.CreateSubdivisionSchemeAttr('none')
        mp.CreateDoubleSidedAttr(True)
        if VN is not None and len(VN) == len(V):
            if cinematic_preset:
                clean_n, n_interp = _sanitize_flat_face_normals(V, VN, F)
            else:
                clean_n, n_interp = VN, 'vertex'
            mp.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(clean_n, np.float32)))
            mp.SetNormalsInterpolation(n_interp)
        if VT is not None and len(VT) == len(V):
            UsdGeom.PrimvarsAPI(mp).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, 'vertex').Set(
                Vt.Vec2fArray.FromNumpy(np.ascontiguousarray(VT, np.float32))
            )
        UsdShade.MaterialBindingAPI.Apply(mp.GetPrim()).Bind(mat)
        if opt_pbr and is_win_glass:
            UsdGeom.PrimvarsAPI(mp).CreatePrimvar('doNotCastShadows', Sdf.ValueTypeNames.Bool).Set(True)
        n_mesh += 1

    UsdGeom.Xform.Define(stage, '/World/Home/Lights')
    env_hdri = os.environ.get('RHG_OVRTX_HDRI')
    hdri = Path(hdri_path) if hdri_path else (Path(env_hdri) if env_hdri else None)
    l_scale = float(rand['light_intensity_scale'])
    k_off = float(rand['kelvin_offset'])

    if not opt_pbr:
        dome = UsdLux.DomeLight.Define(stage, '/World/Lights/sky')
        dome.CreateIntensityAttr(1000.0 * l_scale)
        dome.CreateColorAttr(Gf.Vec3f(0.93, 0.96, 1.0))
        sun = UsdLux.DistantLight.Define(stage, '/World/Home/Lights/sun')
        sun.CreateIntensityAttr(900.0 * l_scale)
        sun.CreateAngleAttr(2.0)
        UsdGeom.Xformable(sun).AddRotateXYZOp().Set(Gf.Vec3f(38.0, 18.0, 25.0))
        for idx, l in enumerate(x for x in E.get('lights', []) if 'softbox' in x['name']):
            rl = UsdLux.RectLight.Define(stage, f'/World/Home/Lights/softbox{idx:02d}')
            rl.CreateWidthAttr(1.2)
            rl.CreateHeightAttr(1.2)
            rl.CreateIntensityAttr(5000.0 * l_scale)
            rl.CreateColorAttr(Gf.Vec3f(1.0, 0.96, 0.9))
            UsdGeom.Xformable(rl).AddTranslateOp().Set(Gf.Vec3d(float(l['pos'][0]), float(l['pos'][1]), 2.88))
    else:
        dome = UsdLux.DomeLight.Define(stage, '/World/Lights/sky')
        if hdri is not None and hdri.is_file():
            dome.CreateTextureFileAttr(Sdf.AssetPath(str(hdri.resolve())))
            dome.CreateTextureFormatAttr(UsdLux.Tokens.latlong)
            dome.CreateIntensityAttr((540.0 if bright_preset else 520.0) * l_scale)
            if abs(rand['hdri_yaw_deg']) > 1e-3:
                UsdGeom.Xformable(dome).AddRotateZOp().Set(float(rand['hdri_yaw_deg']))
        else:
            dome.CreateIntensityAttr((320.0 if bright_preset else 300.0) * l_scale)
            dome.CreateColorAttr(Gf.Vec3f(0.88, 0.94, 1.0))

        sun = UsdLux.DistantLight.Define(stage, '/World/Home/Lights/sun')
        sun.CreateIntensityAttr((780.0 if bright_preset else 920.0) * l_scale)
        sun.CreateAngleAttr(3.6 if bright_preset else 2.5)
        sun.CreateEnableColorTemperatureAttr(True)
        sun.CreateColorTemperatureAttr(float(np.clip(5600.0 + k_off, 3200.0, 7200.0)))
        sun_l = next((x for x in E.get('lights', []) if x.get('type') == 'SUN'), None)
        if sun_l and sun_l.get('dir'):
            UsdGeom.Xformable(sun).AddTransformOp().Set(_basis_transform(sun_l['dir']))
        else:
            UsdGeom.Xformable(sun).AddRotateXYZOp().Set(Gf.Vec3f(42.0, 22.0, 30.0))

        for idx, wl in enumerate(x for x in E.get('lights', []) if 'window' in x['name'].lower()):
            rl = UsdLux.RectLight.Define(stage, f'/World/Home/Lights/win_portal_{idx:02d}')
            if bright_preset:
                rl.CreateWidthAttr(max(0.8, min(2.0, float(wl.get('size') or 1.3))))
                rl.CreateHeightAttr(0.60)
                rl.CreateIntensityAttr(1500.0 * l_scale)
            else:
                rl.CreateWidthAttr(max(0.7, min(1.8, float(wl.get('size') or 1.2))))
                rl.CreateHeightAttr(0.50)
                rl.CreateIntensityAttr(1350.0 * l_scale)
            rl.CreateEnableColorTemperatureAttr(True)
            rl.CreateColorTemperatureAttr(float(np.clip(6500.0 + k_off, 3800.0, 7800.0)))
            rl.CreateNormalizeAttr(False)
            rl.GetPrim().CreateAttribute('visibleInPrimaryRay', Sdf.ValueTypeNames.Bool).Set(False)
            pos = np.asarray(wl['pos'], float)
            ldir = np.asarray(wl.get('dir', [0, 0, -1]), float)
            ldir /= max(np.linalg.norm(ldir), 1e-6)
            top_pos = (pos[0] + 0.22 * ldir[0], pos[1] + 0.22 * ldir[1], 2.45)
            aim = np.array([ldir[0] * 0.82, ldir[1] * 0.82, -0.57])
            UsdGeom.Xformable(rl).AddTransformOp().Set(_basis_transform(aim, top_pos))

        for ridx, r in enumerate(rooms):
            x0, y0, x1, y1 = [float(v) for v in r['bounds']]
            w_m, d_m = abs(x1 - x0), abs(y1 - y0)
            area = w_m * d_m
            rtype = r.get('type', '')
            if max(w_m, d_m) > 5.5:
                if w_m >= d_m:
                    centers = [(x0 + 0.30 * w_m, 0.5 * (y0 + y1)), (x0 + 0.70 * w_m, 0.5 * (y0 + y1))]
                else:
                    centers = [(0.5 * (x0 + x1), y0 + 0.30 * d_m), (0.5 * (x0 + x1), y0 + 0.70 * d_m)]
            else:
                centers = [(0.5 * (x0 + x1), 0.5 * (y0 + y1))]
            per_area = area / len(centers)
            kelvin = float(np.clip((4800.0 if rtype in ('kitchen', 'bathroom') else 4200.0) + k_off, 2900.0, 6500.0))
            if bright_preset:
                radius = float(np.clip(math.sqrt(per_area) * 0.14, 0.26, 0.46))
                intensity = float(np.clip(1850.0 + 100.0 * per_area, 2050.0, 3550.0)) * l_scale
            else:
                radius = float(np.clip(math.sqrt(per_area) * 0.12, 0.22, 0.42))
                intensity = float(np.clip(1500.0 + 95.0 * per_area, 1700.0, 3200.0)) * l_scale
            for k, (lx, ly) in enumerate(centers):
                dl = UsdLux.DiskLight.Define(stage, f'/World/Home/Lights/room_{ridx:02d}_{k}')
                dl.CreateRadiusAttr(radius)
                dl.CreateIntensityAttr(intensity)
                dl.CreateEnableColorTemperatureAttr(True)
                dl.CreateColorTemperatureAttr(kelvin)
                dl.GetPrim().CreateAttribute('visibleInPrimaryRay', Sdf.ValueTypeNames.Bool).Set(False)
                UsdGeom.Xformable(dl).AddTranslateOp().Set(Gf.Vec3d(lx, ly, 2.92))

        if use_practical_lamps:
            # Add warm 2750 K accent sphere lights inside existing scene table/floor lamps (respecting hidden_entities)
            lamp_eids = {
                str(row['entity_id'])
                for row in manifest.get('entities', [])
                if isinstance(row, dict)
                and row.get('entity_id')
                and any(k in str(row.get('category', '')).lower() for k in ('lamp', 'light'))
            }
            lamp_bounds: dict[str, list[tuple[list[float], list[float]]]] = {}
            for p in E.get('parts', []):
                eid = str(p.get('entity') or '')
                if not eid or eid in hidden:
                    continue
                low_eid = eid.lower()
                if (eid in lamp_eids or 'lamp' in low_eid or 'lighting' in low_eid) and p.get('lo') and p.get('hi'):
                    lamp_bounds.setdefault(eid, []).append((p['lo'], p['hi']))
            for lidx, (leid, blist) in enumerate(sorted(lamp_bounds.items())):
                l_lo = [min(b[0][k] for b in blist) for k in range(3)]
                l_hi = [max(b[1][k] for b in blist) for k in range(3)]
                h_lamp = l_hi[2] - l_lo[2]
                lx = 0.5 * (l_lo[0] + l_hi[0])
                ly = 0.5 * (l_lo[1] + l_hi[1])
                # Floor lamps (>1 m) carry the shade near the top; table lamps sit around 58% height
                lz = (l_lo[2] + min(0.82 * h_lamp, max(0.55 * h_lamp, h_lamp - 0.18))) if h_lamp > 1.0 else (l_lo[2] + 0.58 * h_lamp)
                sl = UsdLux.SphereLight.Define(stage, f'/World/Home/Lights/practical_lamp_{lidx:02d}')
                sl.CreateRadiusAttr(0.055)
                sl.CreateIntensityAttr(2400.0 * l_scale)
                sl.CreateEnableColorTemperatureAttr(True)
                sl.CreateColorTemperatureAttr(float(np.clip(2750.0 + 0.4 * k_off, 2200.0, 3800.0)))
                sl.GetPrim().CreateAttribute('visibleInPrimaryRay', Sdf.ValueTypeNames.Bool).Set(False)
                UsdGeom.Xformable(sl).AddTranslateOp().Set(Gf.Vec3d(lx, ly, lz))

    # Optional Gym-Anything-style procedural tabletop clutter with custom MDL shaders (visual-only in render stage)
    resolved_clutter: list[dict[str, Any]] = list(clutter_items or [])
    if not resolved_clutter and auto_clutter:
        resolved_clutter = _auto_generate_scene_clutter(
            export_dir, E, manifest, bin_archive,
            seed=clutter_seed, max_per_surface=clutter_max_per_surface,
        )

    n_clutter_rendered = 0
    has_dielectrics = False
    if resolved_clutter:
        from procedural_assets import author_procedural_asset_in_stage, build_procedural_asset, ensure_mdl_shaders

        UsdGeom.Xform.Define(stage, '/World/Clutter')
        mdl_dir = ensure_mdl_shaders(out_usd.parent)
        proc_tex_dir = out_usd.parent / '_procedural_textures'
        for cidx, item in enumerate(resolved_clutter):
            cat = str(item.get('category', 'mug'))
            vseed = int(item.get('variant_seed', cidx))
            asset = build_procedural_asset(cat, seed=vseed, fallback_to_mug=True)
            if any(str(sm.material.get('shader', '')).lower() == 'dielectric' for sm in asset.submeshes):
                has_dielectrics = True
            px, py, pz = item['pos_m']
            z_base = float(item.get('z_base_m', pz - 0.5 * float(item.get('height_m', 0.10))))
            yaw = float(item.get('yaw_rad', 0.0))
            safe_id = ''.join(ch if ch.isalnum() or ch == '_' else '_' for ch in str(item.get('object_id', f'c_{cidx}')))
            author_procedural_asset_in_stage(
                stage,
                f'/World/Clutter/{safe_id}_{cidx:02d}',
                asset,
                pos_xyz=(float(px), float(py), z_base + 0.0008),
                yaw_rad=yaw,
                mdl_dir=mdl_dir,
                tex_dir=proc_tex_dir,
                looks_prefix='/World/Looks/Procedural',
                opt_pbr=opt_pbr,
                add_physics=False,
            )
            n_clutter_rendered += 1

    n_door_frames = 0
    if use_door_frames:
        n_door_frames = _author_door_frames(
            stage, E, manifest, mat_cache=mat_cache, tex_dir=tex_dir, png_cache=png_cache, opt_pbr=opt_pbr,
        )

    n_curtains_rendered = 0
    if use_curtains:
        from procedural_assets import ensure_mdl_shaders

        mdl_dir_c = ensure_mdl_shaders(out_usd.parent)
        n_curtains_rendered = _author_procedural_curtains(
            stage, E, manifest, mdl_dir=mdl_dir_c, tex_dir=out_usd.parent / '_procedural_textures',
            opt_pbr=opt_pbr, seed=clutter_seed,
        )

    rs = stage.DefinePrim('/Render/Settings', 'RenderSettings')
    _apply_rtx_settings(
        rs, mode=mode, spp=spp, opt_pbr=opt_pbr,
        bright_preset=bright_preset, cinematic_preset=cinematic_preset,
        has_dielectrics=has_dielectrics,
    )

    cam_specs = cameras if cameras is not None else default_room_cameras(manifest, E)
    products = {}
    for idx, cc in enumerate(cam_specs):
        cam_path = f"/World/Cameras/{cc['name']}"
        cam = UsdGeom.Camera.Define(stage, cam_path)
        pos = Gf.Vec3d(*cc['pos'])
        tgt = Gf.Vec3d(*cc['target'])
        up = Gf.Vec3d(*cc.get('up', (0, 0, 1)))
        UsdGeom.Xformable(cam).AddTransformOp().Set(Gf.Matrix4d().SetLookAt(pos, tgt, up).GetInverse())
        # On a metersPerUnit=1.0 stage, UsdGeomCamera aperture/focalLength are in tenths of meters (0.20955 => 20.955 mm).
        # Use exact physical 20.955 mm sensor width when DOF is enabled so circle-of-confusion scales accurately.
        ha = 0.20955 if (dof_fstop is not None and float(dof_fstop) > 0.0) else 20.955
        va = ha * cc['height'] / cc['width']
        focal = float(va / 2.0 / math.tan(math.radians(cc['fovy']) / 2.0))
        cam.CreateHorizontalApertureAttr(ha)
        cam.CreateVerticalApertureAttr(va)
        cam.CreateFocalLengthAttr(focal)
        cam.CreateClippingRangeAttr(Gf.Vec2f(float(cc.get('znear', 0.02)), float(cc.get('zfar', 100.0))))
        if dof_fstop is not None and float(dof_fstop) > 0.0:
            focus_dist = float(np.linalg.norm(np.asarray(cc['target'], float) - np.asarray(cc['pos'], float)))
            cam.CreateFocusDistanceAttr(max(0.25, focus_dist))
            cam.CreateFStopAttr(float(dof_fstop))
        if opt_pbr:
            _apply_camera_exposure(cam.GetPrim(), iso=eff_iso, fstop=fstop, shutter=shutter)

        var_path = f'/Render/Vars/LdrColor_{idx}'
        rvar = UsdRender.Var.Define(stage, var_path)
        rvar.CreateSourceNameAttr('LdrColor')
        rvar.CreateDataTypeAttr('color4f')

        prod_path = f'/Render/Products/Prod_{idx}'
        rprod = UsdRender.Product.Define(stage, prod_path)
        rprod.CreateResolutionAttr(Gf.Vec2i(int(cc['width']), int(cc['height'])))
        rprod.CreateCameraRel().SetTargets([Sdf.Path(cam_path)])
        rprod.CreateOrderedVarsRel().SetTargets([Sdf.Path(var_path)])
        _apply_rtx_settings(
            rprod.GetPrim(), mode=mode, spp=spp, opt_pbr=opt_pbr,
            bright_preset=bright_preset, cinematic_preset=cinematic_preset,
            has_dielectrics=has_dielectrics,
        )
        products[prod_path] = (cc['name'], var_path, cc)

    stage.GetRootLayer().Save()
    del stage
    meta = dict(
        n_mesh=n_mesh,
        n_mat=len(mat_cache),
        n_cams=len(products),
        n_rooms=len(rooms),
        n_clutter_rendered=n_clutter_rendered,
        n_curtains_rendered=n_curtains_rendered,
        n_door_frames=n_door_frames,
        door_open_deg=eff_door_open_deg,
        practical_lamps=use_practical_lamps,
        house_albedo=round(float(house_albedo), 3),
        effective_iso=round(float(eff_iso), 1),
        preset=preset,
        mode=mode,
        spp=spp,
        randomization=rand,
    )
    return products, meta


def render_stage_cameras(
    renderer,
    usd_path: Path,
    products: dict,
    *,
    steps: int = 20,
    batch_size: int = 4,
) -> dict[str, tuple[np.ndarray, dict]]:
    """Open `usd_path` in an existing ovrtx.Renderer and render all RenderProducts in VRAM-safe batches."""
    import ovrtx

    t_load0 = time.perf_counter()
    renderer.open_usd(str(usd_path.resolve()))
    t_load1 = time.perf_counter()

    results: dict[str, tuple[np.ndarray, dict]] = {}
    prod_items = list(products.items())
    for bi in range(0, len(prod_items), max(1, batch_size)):
        batch = prod_items[bi:bi + batch_size]
        prod_set = {p for p, _ in batch}
        if hasattr(renderer, 'clear_history'):
            renderer.clear_history(prod_set)
        last_out = None
        for _ in range(steps):
            last_out = renderer.step(prod_set, 1.0 / 30.0)
            if all(bool(po.frames and po.frames[-1].converged) for po in last_out.values()):
                break
        for prod_path, (cname, var_path, _cc) in batch:
            frame = last_out[prod_path].frames[-1]
            rv = frame.render_vars[var_path]
            if rv.status != ovrtx.EventStatus.COMPLETED:
                raise RuntimeError(f'RenderVar failed for {cname}: {rv.error_message}')
            with rv.map(device=ovrtx.Device.CPU) as mapped:
                arr = np.from_dlpack(mapped).copy()
            if arr.dtype != np.uint8:
                arr = (np.clip(arr, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
            if arr.ndim == 3 and arr.shape[-1] == 4:
                arr = arr[:, :, :3]
            stats = compute_image_stats(arr, camera=cname, converged=bool(frame.converged), load_s=t_load1 - t_load0)
            results[cname] = (arr, stats)
        last_out = None
    return results


def export_blend_for_ovrtx(
    blend_path: Path,
    export_dir: Path,
    *,
    blender: str | Path,
    arch_max_tex: int = 2048,
    max_tex: int = 1024,
    binary_only: bool = True,
) -> Path:
    """Invoke Blender in background mode with src/export_pbr_scene.py to produce full-PBR scene files."""
    exporter = Path(__file__).resolve().parent / 'export_pbr_scene.py'
    cmd = [
        str(blender), '--background', '--python-exit-code', '1',
        str(blend_path), '--python', str(exporter), '--',
        '--arch-max-tex', str(int(arch_max_tex)), '--max-tex', str(int(max_tex)),
    ]
    if binary_only:
        cmd.append('--binary-only')
    cmd.append(str(export_dir))
    completed = subprocess.run(cmd, check=False)
    if completed.returncode != 0:
        raise RuntimeError(f'Blender PBR export failed with exit code {completed.returncode}')
    return export_dir


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Render whole-home RoboHome PBR scenes with OVRTX PathTracing.')
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument('--export', type=Path, help='export_pbr_scene.py output directory')
    src.add_argument('--blend', type=Path, help='saved RoboHome .blend scene (auto-exported via Blender)')
    ap.add_argument('--manifest', type=Path, default=None, help='composition_manifest.runtime.json or home.json')
    ap.add_argument('--out', required=True, type=Path, help='output directory for USD, images, manifest, and audit')
    ap.add_argument('--blender', default=None, help='Blender executable (required when using --blend; defaults to RHG_BLENDER)')
    ap.add_argument('--preset', choices=['opt_pbr', 'opt_pbr_bright', 'opt_pbr_cinematic', 'baseline'], default='opt_pbr')
    ap.add_argument('--mode', choices=['PathTracing', 'RealTimePathTracing'], default=os.environ.get('RHG_OVRTX_MODE', 'PathTracing'))
    ap.add_argument('--gpu', default=os.environ.get('RHG_OVRTX_GPU', '0'), help='active CUDA GPU index (avoid CUDA_VISIBLE_DEVICES)')
    ap.add_argument('--spp', type=int, default=64)
    ap.add_argument('--steps', type=int, default=20)
    ap.add_argument('--iso', type=float, default=280.0, help='base ISO (auto-scaled by house albedo unless --fixed-iso)')
    ap.add_argument('--fixed-iso', action='store_true', help='disable house albedo adaptive ISO scaling')
    ap.add_argument('--no-ceiling', action='store_true', help='hide ceiling slabs (e.g. top-down overview)')
    ap.add_argument('--all-rooms', action='store_true', help='render every room in manifest instead of primary 4 rooms')
    ap.add_argument('--views', default=None, help='optional comma-separated camera names to render')
    ap.add_argument('--hdri', type=Path, default=None, help='optional exterior latlong .exr/.hdr sky map')
    ap.add_argument('--hdri-preset', default=None, help='optional pinned CC0 Poly Haven HDRI preset name')
    ap.add_argument('--width', type=int, default=1280)
    ap.add_argument('--height', type=int, default=720)
    ap.add_argument('--format', choices=['jpg', 'png'], default='jpg')
    ap.add_argument('--cache-root', type=Path, default=None, help='persistent OVRTX shader/DDC cache directory')
    ap.add_argument('--share-export-cache', action='store_true', help='reuse mtime-validated PNG/NPZ caches inside --export directory')
    ap.add_argument('--randomize-seed', type=int, default=None, help='optional deterministic appearance randomization seed')
    ap.add_argument('--randomize-split', choices=['train', 'test'], default='train', help='disjoint train/test appearance randomization pool')
    ap.add_argument('--wb-gains', default=None, help='optional comma-separated post-tonemap linearized sRGB white-balance gains, e.g. 0.96,1.0,1.06')
    ap.add_argument('--clutter', type=Path, default=None, help='optional clutter_manifest.json to render as procedural MDL props')
    ap.add_argument('--auto-clutter', action='store_true', help='automatically populate tabletops with procedural MDL household props')
    ap.add_argument('--clutter-seed', type=int, default=7)
    ap.add_argument('--clutter-max-per-surface', type=int, default=5)
    ap.add_argument('--clutter-closeups', action='store_true', help='also render macro close-up hero views of populated tabletops')
    ap.add_argument('--practical-lamps', action='store_true', help='enable warm 2750K accent lights inside existing scene lamps')
    ap.add_argument('--dof-fstop', type=float, default=None, help='optional camera aperture f-stop for subtle physical depth of field')
    ap.add_argument('--auto-curtains', action='store_true', default=None, help='author procedural pleated curtains & rods on living/bedroom windows')
    ap.add_argument('--no-auto-curtains', action='store_false', dest='auto_curtains', help='disable procedural curtains even in opt_pbr_cinematic')
    ap.add_argument('--door-open-deg', type=float, default=None, help='repose hinged interior door leaves from 90 deg open to target ajar angle (e.g. 35)')
    ap.add_argument('--door-frames', action='store_true', default=None, help='author wood-trim door frames on doorways lacking explicit frame geometry')
    args = ap.parse_args(argv)

    wb_gains = parse_wb_gains(args.wb_gains)

    import ovrtx
    from PIL import Image

    t0 = time.perf_counter()
    args.out.mkdir(parents=True, exist_ok=True)
    cache_env = os.environ.get('RHG_OVRTX_CACHE')
    cache_root = args.cache_root or (Path(cache_env) if cache_env else Path(tempfile.gettempdir()) / 'robohome_ovrtx_cache')
    cache_root.mkdir(parents=True, exist_ok=True)

    manifest_path = args.manifest
    export_dir = args.export
    if args.blend is not None:
        blender = args.blender or os.environ.get('RHG_BLENDER')
        if not blender:
            raise RuntimeError('--blend requires --blender or RHG_BLENDER')
        if manifest_path is None:
            sibling = args.blend.resolve().parent / 'composition_manifest.runtime.json'
            if sibling.is_file():
                manifest_path = sibling
        export_dir = args.out / '_pbr_export'
        export_blend_for_ovrtx(args.blend, export_dir, blender=blender)

    resolved_hdri = args.hdri
    if resolved_hdri is None and args.hdri_preset:
        from visual_assets import fetch_hdri
        resolved_hdri = fetch_hdri(args.hdri_preset, allow_download=True)

    usd_path = args.out / f'scene_{args.preset}.usdc'
    E = load_export_json(export_dir)
    manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path and manifest_path.is_file() else {}
    clutter_items: list[dict[str, Any]] | None = None
    if args.clutter is not None:
        if not args.clutter.is_file():
            raise FileNotFoundError(f'--clutter file not found: {args.clutter}')
        cdata = json.loads(args.clutter.read_text(encoding='utf-8'))
        if isinstance(cdata, dict):
            if 'objects' not in cdata or not isinstance(cdata['objects'], list):
                raise ValueError(f'--clutter JSON dict must contain an "objects" list: {args.clutter}')
            clutter_items = cdata['objects']
        elif isinstance(cdata, list):
            clutter_items = cdata
        else:
            raise ValueError(f'--clutter JSON must be a list or {{"objects": [...]}}: {args.clutter}')
    elif args.auto_clutter:
        cache_dir = None if args.share_export_cache else args.out
        bin_arc = load_binary_mesh_archive(export_dir, E.get('parts', []), auto_build_cache=True, cache_dir=cache_dir)
        clutter_items = _auto_generate_scene_clutter(
            export_dir, E, manifest, bin_arc,
            seed=args.clutter_seed, max_per_surface=args.clutter_max_per_surface,
        )
        (args.out / 'clutter_rendered.json').write_text(
            json.dumps({'schema': 'robohome.clutter.v2', 'seed': args.clutter_seed, 'n_objects': len(clutter_items), 'objects': clutter_items}, indent=2) + '\n',
            encoding='utf-8',
        )

    req_views = [v.strip() for v in args.views.split(',') if v.strip()] if args.views else None
    rooms_norm = normalize_rooms(manifest)
    cams = default_room_cameras(
        manifest, E, width=args.width, height=args.height, all_rooms=args.all_rooms, views=req_views,
    )
    if args.clutter_closeups and clutter_items:
        cams.extend(default_clutter_closeup_cameras(clutter_items, width=args.width, height=args.height, rooms=rooms_norm))

    products, meta = build_wholehome_stage(
        export_dir,
        manifest_path,
        usd_path,
        cameras=cams,
        preset=args.preset,
        mode=args.mode,
        spp=args.spp,
        iso=args.iso,
        auto_iso=not args.fixed_iso,
        include_ceiling=not args.no_ceiling,
        hdri_path=resolved_hdri,
        randomize_seed=args.randomize_seed,
        randomize_split=args.randomize_split,
        share_export_cache=args.share_export_cache,
        clutter_items=clutter_items,
        auto_clutter=False,
        clutter_seed=args.clutter_seed,
        clutter_max_per_surface=args.clutter_max_per_surface,
        practical_lamps=(True if args.practical_lamps else None),
        dof_fstop=args.dof_fstop,
        auto_curtains=args.auto_curtains,
        door_open_deg=args.door_open_deg,
        door_frames=args.door_frames,
    )
    meta['wb_gains'] = list(wb_gains)
    t_usd = time.perf_counter()

    cfg = ovrtx.RendererConfig(
        active_cuda_gpus=str(args.gpu),
        cache_root_path=str(cache_root),
        texture_streaming_mode=ovrtx.TextureStreamingMode.DISABLE,
        enable_pathtracing=(args.mode == 'PathTracing'),
        enable_realtimepathtracing=(args.mode == 'RealTimePathTracing'),
        suppress_deprecation_warnings=True,
        log_level='warn',
    )
    renderer = ovrtx.Renderer(cfg)
    t_init = time.perf_counter()
    try:
        rendered = render_stage_cameras(renderer, usd_path, products, steps=args.steps)
        t_ren = time.perf_counter()
        cam_metrics = []
        manifest_views = []
        all_ok = True
        for cname, (arr, stats) in rendered.items():
            if wb_gains != (1.0, 1.0, 1.0):
                arr = apply_linear_white_balance(arr, wb_gains)
                stats = compute_image_stats(
                    arr,
                    camera=cname,
                    converged=stats['converged'],
                    load_s=stats['load_s'],
                )
            ext = args.format
            img_name = f'{args.preset}_{cname}.{ext}'
            img_path = args.out / img_name
            if ext == 'jpg':
                Image.fromarray(arr).save(img_path, quality=92)
            else:
                Image.fromarray(arr).save(img_path)
            cam_metrics.append(stats)
            manifest_views.append(dict(name=cname, path=img_name, width=stats['shape'][1], height=stats['shape'][0]))
            if stats['mean_luma'] < 2.0 or not stats['converged']:
                all_ok = False
            print(f'  {cname}: mean={stats["mean_luma"]} p95={stats["p95_luma"]} hi={stats["clip_hi_pct"]}% lo={stats["clip_lo_pct"]}%', flush=True)

        summary = dict(
            **meta,
            usd_s=round(t_usd - t0, 2),
            init_s=round(t_init - t_usd, 2),
            render_s=round(t_ren - t_init, 2),
            total_s=round(time.perf_counter() - t0, 2),
            cameras=cam_metrics,
        )
        (args.out / f'metrics_{args.preset}.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
        (args.out / 'camera_manifest.json').write_text(
            json.dumps(dict(renderer='ovrtx', views=manifest_views, actual_views=[v['name'] for v in manifest_views]), indent=2) + '\n',
            encoding='utf-8',
        )
        (args.out / 'render_audit.json').write_text(
            json.dumps(dict(passed=all_ok, renderer='ovrtx', cameras=cam_metrics), indent=2) + '\n',
            encoding='utf-8',
        )
        print(json.dumps(dict(out=str(args.out), **meta, render_s=summary['render_s'], total_s=summary['total_s'])), flush=True)
        return 0 if all_ok else 1
    finally:
        renderer.destroy()
        gc.collect()


if __name__ == '__main__':
    raise SystemExit(main())
