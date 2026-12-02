"""Pinned CC0 Poly Haven visual asset & HDRI dresser with automatic MaterialX -> OmniPBR rebinding.

Follows Gym-Anything's visual-only dressing pattern (`dressing.py` / `visual_assets.py`):
  - Pins CC0 Poly Haven 2K HDRIs, 2K scanned PBR texture sets (with physical `tile_m` scaling),
    and visual-only `.usdc` dressing props in a local cache (`RHG_VISUAL_ASSET_CACHE`).
  - Automatically rebinds referenced Poly Haven USD materials to `OmniPBR.mdl` because OVRTX
    does not compile MaterialX graphs natively.
  - Operates completely offline when cached and never blocks offline rendering if network is absent.
"""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import shutil
import urllib.request
from typing import Any


POLYHAVEN_HDRIS: dict[str, dict[str, str]] = {
    'warm_interior_day': {
        'url': 'https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/2k/kloofendal_48d_partly_cloudy_puresky_2k.hdr',
        'filename': 'kloofendal_48d_partly_cloudy_puresky_2k.hdr',
    },
    'soft_overcast_sky': {
        'url': 'https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/2k/qwantani_dusk_2_puresky_2k.hdr',
        'filename': 'qwantani_dusk_2_puresky_2k.hdr',
    },
    'studio_loft': {
        'url': 'https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/2k/photo_studio_loft_hall_2k.hdr',
        'filename': 'photo_studio_loft_hall_2k.hdr',
    },
}

POLYHAVEN_TEXTURES: dict[str, dict[str, Any]] = {
    'terry_cloth': {
        'tile_m': 0.365,
        'files': {
            'diffuse': 'https://dl.polyhaven.org/file/ph-assets/Textures/jpg/2k/terry_cloth/terry_cloth_diff_2k.jpg',
            'normal': 'https://dl.polyhaven.org/file/ph-assets/Textures/jpg/2k/terry_cloth/terry_cloth_nor_gl_2k.jpg',
            'roughness': 'https://dl.polyhaven.org/file/ph-assets/Textures/jpg/2k/terry_cloth/terry_cloth_rough_2k.jpg',
        },
    },
    'terracotta_floor_tiles': {
        'tile_m': 1.0,
        'files': {
            'diffuse': 'https://dl.polyhaven.org/file/ph-assets/Textures/jpg/2k/terracotta_floor_tiles/terracotta_floor_tiles_diff_2k.jpg',
            'normal': 'https://dl.polyhaven.org/file/ph-assets/Textures/jpg/2k/terracotta_floor_tiles/terracotta_floor_tiles_nor_gl_2k.jpg',
            'roughness': 'https://dl.polyhaven.org/file/ph-assets/Textures/jpg/2k/terracotta_floor_tiles/terracotta_floor_tiles_rough_2k.jpg',
        },
    },
}


def default_cache_dir() -> Path:
    env = os.environ.get('RHG_VISUAL_ASSET_CACHE')
    if env:
        return Path(env)
    return Path.home() / '.cache' / 'robohome' / 'visual_assets'


def _download_file(url: str, dst: Path, *, sha256: str | None = None, timeout_s: float = 30.0) -> Path:
    if dst.is_file() and dst.stat().st_size > 0:
        if sha256 is None or hashlib.sha256(dst.read_bytes()).hexdigest() == sha256:
            return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + f'.{os.getpid()}.tmp')
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'RoboHome-VisualAssets/1.0'})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp, tmp.open('wb') as fh:
            shutil.copyfileobj(resp, fh)
        if sha256 is not None:
            actual = hashlib.sha256(tmp.read_bytes()).hexdigest()
            if actual != sha256:
                raise ValueError(f'SHA256 mismatch for {url}: expected {sha256}, got {actual}')
        os.replace(tmp, dst)
        return dst
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def fetch_hdri(name: str, *, cache_dir: Path | None = None, allow_download: bool = True) -> Path | None:
    """Resolve a pinned CC0 Poly Haven 2K HDRI from cache (or download if permitted)."""
    spec = POLYHAVEN_HDRIS.get(name)
    if spec is None:
        p = Path(name)
        return p if p.is_file() else None
    root = (cache_dir or default_cache_dir()) / 'hdris'
    dst = root / spec['filename']
    if dst.is_file() and dst.stat().st_size > 0:
        return dst
    if not allow_download:
        return None
    try:
        return _download_file(spec['url'], dst)
    except Exception:
        return None


def fetch_pbr_texture_set(name: str, *, cache_dir: Path | None = None, allow_download: bool = False) -> dict[str, Path] | None:
    """Resolve a cached CC0 Poly Haven 2K PBR texture set (diffuse, normal, roughness)."""
    spec = POLYHAVEN_TEXTURES.get(name)
    if spec is None:
        return None
    root = (cache_dir or default_cache_dir()) / 'textures' / name
    out: dict[str, Path] = {}
    for chan, url in spec['files'].items():
        fname = url.rsplit('/', 1)[-1]
        dst = root / fname
        if dst.is_file() and dst.stat().st_size > 0:
            out[chan] = dst
        elif allow_download:
            try:
                out[chan] = _download_file(url, dst)
            except Exception:
                return None
        else:
            return None
    return out


def rebind_usd_to_omnipbr(
    stage,
    root_path: str,
    tex_dir: Path,
    *,
    looks_prefix: str = '/World/Looks/Dressing',
) -> int:
    """Rebind referenced external USD (e.g. Poly Haven MaterialX/UsdPreviewSurface) materials to OmniPBR.mdl."""
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

    root = stage.GetPrimAtPath(root_path)
    if not root or not root.IsValid():
        return 0

    UsdGeom.Scope.Define(stage, looks_prefix)
    rebound_cache: dict[str, Any] = {}
    rebound_count = 0

    for prim in Usd.PrimRange(root):
        if prim.GetTypeName() == 'BasisCurves':
            prim.SetActive(False)
            continue
        if not prim.IsA(UsdGeom.Gprim):
            continue
        src_mat, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
        if not src_mat:
            continue
        mkey = str(src_mat.GetPath())
        if mkey not in rebound_cache:
            # Scan source material children for texture asset paths (diffuse / normal / roughness / metallic)
            found: dict[str, Path] = {}
            for sub in Usd.PrimRange(src_mat.GetPrim()):
                for attr in sub.GetAttributes():
                    val = attr.Get()
                    if isinstance(val, Sdf.AssetPath) and val.resolvedPath:
                        p = Path(val.resolvedPath)
                        if not p.is_file():
                            continue
                        low = p.name.lower()
                        if any(k in low for k in ('diff', 'albedo', 'basecolor', 'color')):
                            found.setdefault('diffuse', p)
                        elif any(k in low for k in ('nor_gl', 'normal', 'nor')):
                            found.setdefault('normal', p)
                        elif 'rough' in low:
                            found.setdefault('roughness', p)
                        elif 'metal' in low:
                            found.setdefault('metallic', p)

            safe_name = src_mat.GetPrim().GetName()
            mpath = f'{looks_prefix}/{safe_name}_{len(rebound_cache):03d}'
            mat = UsdShade.Material.Define(stage, mpath)
            sh = UsdShade.Shader.Define(stage, mpath + '/Shader')
            sh.CreateImplementationSourceAttr(UsdShade.Tokens.sourceAsset)
            sh.SetSourceAsset(Sdf.AssetPath('OmniPBR.mdl'), 'mdl')
            sh.SetSourceAssetSubIdentifier('OmniPBR', 'mdl')
            tex_dir.mkdir(parents=True, exist_ok=True)

            if 'diffuse' in found:
                dst = tex_dir / found['diffuse'].name
                if not dst.exists():
                    shutil.copy2(found['diffuse'], dst)
                inp = sh.CreateInput('diffuse_texture', Sdf.ValueTypeNames.Asset)
                inp.Set(str(dst.resolve()))
                inp.GetAttr().SetColorSpace('sRGB')
                sh.CreateInput('diffuse_tint', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(1.0, 1.0, 1.0))
            else:
                sh.CreateInput('diffuse_color_constant', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.65, 0.65, 0.65))

            sh.CreateInput('reflection_roughness_constant', Sdf.ValueTypeNames.Float).Set(0.55)
            if 'roughness' in found:
                dst = tex_dir / found['roughness'].name
                if not dst.exists():
                    shutil.copy2(found['roughness'], dst)
                rinp = sh.CreateInput('reflectionroughness_texture', Sdf.ValueTypeNames.Asset)
                rinp.Set(str(dst.resolve()))
                rinp.GetAttr().SetColorSpace('raw')
                sh.CreateInput('reflection_roughness_texture_influence', Sdf.ValueTypeNames.Float).Set(1.0)
            else:
                sh.CreateInput('reflection_roughness_texture_influence', Sdf.ValueTypeNames.Float).Set(0.0)

            if 'metallic' in found:
                dst = tex_dir / found['metallic'].name
                if not dst.exists():
                    shutil.copy2(found['metallic'], dst)
                minp = sh.CreateInput('metallic_texture', Sdf.ValueTypeNames.Asset)
                minp.Set(str(dst.resolve()))
                minp.GetAttr().SetColorSpace('raw')
                sh.CreateInput('metallic_texture_influence', Sdf.ValueTypeNames.Float).Set(1.0)

            if 'normal' in found:
                dst = tex_dir / found['normal'].name
                if not dst.exists():
                    shutil.copy2(found['normal'], dst)
                ninp = sh.CreateInput('normalmap_texture', Sdf.ValueTypeNames.Asset)
                ninp.Set(str(dst.resolve()))
                ninp.GetAttr().SetColorSpace('raw')
                sh.CreateInput('bump_factor', Sdf.ValueTypeNames.Float).Set(1.0)

            mat.CreateSurfaceOutput('mdl').ConnectToSource(sh.ConnectableAPI(), 'out')
            mat.CreateDisplacementOutput('mdl').ConnectToSource(sh.ConnectableAPI(), 'out')
            mat.CreateVolumeOutput('mdl').ConnectToSource(sh.ConnectableAPI(), 'out')
            rebound_cache[mkey] = mat

        UsdShade.MaterialBindingAPI.Apply(prim).Bind(rebound_cache[mkey])
        rebound_count += 1

    return rebound_count


def reference_dressing_prop(
    stage,
    prim_path: str,
    usd_path: Path,
    *,
    pos_xyz: tuple[float, float, float],
    yaw_rad: float = 0.0,
    scale: float = 1.0,
    tex_dir: Path,
) -> int:
    """Reference a visual-only external USD model (no physics) and rebind its materials to OmniPBR."""
    from pxr import Gf, UsdGeom

    outer = UsdGeom.Xform.Define(stage, prim_path)
    UsdGeom.Xformable(outer).AddTranslateOp().Set(Gf.Vec3d(float(pos_xyz[0]), float(pos_xyz[1]), float(pos_xyz[2])))
    if abs(yaw_rad) > 1e-5:
        UsdGeom.Xformable(outer).AddRotateZOp().Set(float(math.degrees(yaw_rad)))
    if abs(scale - 1.0) > 1e-5:
        UsdGeom.Xformable(outer).AddScaleOp().Set(Gf.Vec3f(float(scale), float(scale), float(scale)))
    inner = UsdGeom.Xform.Define(stage, prim_path + '/asset')
    inner.GetPrim().GetReferences().AddReference(str(usd_path.resolve()))
    return rebind_usd_to_omnipbr(stage, prim_path, tex_dir)
