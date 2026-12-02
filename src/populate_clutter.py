"""Support-surface small manipulable object populator and USD/MJCF physics injector.

Places small household objects onto validated horizontal tabletop surfaces while checking:
  1. Actual mesh-derived occupied 2D surface cells (avoids empty AABB corners on round/L-shaped tables).
  2. Collisions against existing scene entities (e.g. stove on kitchen counter, lamp on nightstand,
     TV on media console) and architecture colliders.
  3. Room- and surface-semantic catalog selection (never placing tableware on beds or lamps).
  4. Optional direct physics injection into MuJoCo MJCF (`home_sim.xml`) and OpenUSD (`scene_physics.usdc`)
     as dynamic rigid bodies with mass, friction, and geometry.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import numpy as np


CATALOG_BY_SURFACE: dict[str, list[dict[str, Any]]] = {
    'kitchen_counter': [
        {'category': 'mug', 'shape': 'cylinder', 'radius_m': 0.075, 'height_m': 0.097, 'mass_kg': 0.28, 'friction': 0.75, 'rgba': [0.85, 0.85, 0.88, 1.0]},
        {'category': 'bottle', 'shape': 'cylinder', 'radius_m': 0.040, 'height_m': 0.283, 'mass_kg': 0.62, 'friction': 0.65, 'rgba': [0.22, 0.52, 0.34, 1.0]},
        {'category': 'bowl', 'shape': 'cylinder', 'radius_m': 0.085, 'height_m': 0.077, 'mass_kg': 0.35, 'friction': 0.70, 'rgba': [0.90, 0.88, 0.82, 1.0]},
        {'category': 'apple', 'shape': 'sphere', 'radius_m': 0.044, 'height_m': 0.096, 'mass_kg': 0.18, 'friction': 0.80, 'rgba': [0.78, 0.16, 0.14, 1.0]},
        {'category': 'kitchen_towel', 'shape': 'box', 'radius_m': 0.145, 'height_m': 0.017, 'mass_kg': 0.12, 'friction': 0.90, 'deformable': True, 'rgba': [0.76, 0.82, 0.86, 1.0]},
    ],
    'dining_table': [
        {'category': 'plate', 'shape': 'cylinder', 'radius_m': 0.127, 'height_m': 0.026, 'mass_kg': 0.42, 'friction': 0.70, 'rgba': [0.94, 0.94, 0.92, 1.0]},
        {'category': 'wine_glass', 'shape': 'cylinder', 'radius_m': 0.040, 'height_m': 0.197, 'mass_kg': 0.22, 'friction': 0.72, 'rgba': [0.85, 0.90, 0.94, 1.0]},
        {'category': 'cup', 'shape': 'cylinder', 'radius_m': 0.039, 'height_m': 0.107, 'mass_kg': 0.22, 'friction': 0.72, 'rgba': [0.35, 0.56, 0.78, 1.0]},
        {'category': 'bottle', 'shape': 'cylinder', 'radius_m': 0.040, 'height_m': 0.283, 'mass_kg': 0.62, 'friction': 0.65, 'rgba': [0.20, 0.45, 0.28, 1.0]},
        {'category': 'napkin', 'shape': 'box', 'radius_m': 0.128, 'height_m': 0.013, 'mass_kg': 0.06, 'friction': 0.92, 'deformable': True, 'rgba': [0.90, 0.86, 0.78, 1.0]},
    ],
    'coffee_table': [
        {'category': 'remote', 'shape': 'box', 'radius_m': 0.092, 'height_m': 0.025, 'mass_kg': 0.11, 'friction': 0.78, 'rgba': [0.18, 0.18, 0.20, 1.0]},
        {'category': 'mug', 'shape': 'cylinder', 'radius_m': 0.075, 'height_m': 0.097, 'mass_kg': 0.28, 'friction': 0.75, 'rgba': [0.82, 0.78, 0.70, 1.0]},
        {'category': 'book', 'shape': 'box', 'radius_m': 0.145, 'height_m': 0.029, 'mass_kg': 0.45, 'friction': 0.75, 'rgba': [0.24, 0.34, 0.52, 1.0]},
        {'category': 'tissue_box', 'shape': 'box', 'radius_m': 0.121, 'height_m': 0.145, 'mass_kg': 0.22, 'friction': 0.80, 'rgba': [0.92, 0.90, 0.85, 1.0]},
    ],
    'desk': [
        {'category': 'mug', 'shape': 'cylinder', 'radius_m': 0.075, 'height_m': 0.097, 'mass_kg': 0.28, 'friction': 0.75, 'rgba': [0.78, 0.82, 0.86, 1.0]},
        {'category': 'notebook', 'shape': 'box', 'radius_m': 0.134, 'height_m': 0.019, 'mass_kg': 0.32, 'friction': 0.75, 'rgba': [0.30, 0.46, 0.62, 1.0]},
        {'category': 'pen_holder', 'shape': 'cylinder', 'radius_m': 0.044, 'height_m': 0.175, 'mass_kg': 0.24, 'friction': 0.80, 'rgba': [0.26, 0.26, 0.28, 1.0]},
    ],
    'nightstand': [
        {'category': 'book', 'shape': 'box', 'radius_m': 0.145, 'height_m': 0.029, 'mass_kg': 0.45, 'friction': 0.75, 'rgba': [0.36, 0.28, 0.24, 1.0]},
        {'category': 'cup', 'shape': 'cylinder', 'radius_m': 0.039, 'height_m': 0.107, 'mass_kg': 0.22, 'friction': 0.72, 'rgba': [0.85, 0.88, 0.90, 1.0]},
        {'category': 'tissue_box', 'shape': 'box', 'radius_m': 0.121, 'height_m': 0.145, 'mass_kg': 0.22, 'friction': 0.80, 'rgba': [0.90, 0.88, 0.82, 1.0]},
    ],
    'default': [
        {'category': 'mug', 'shape': 'cylinder', 'radius_m': 0.075, 'height_m': 0.097, 'mass_kg': 0.28, 'friction': 0.75, 'rgba': [0.82, 0.82, 0.84, 1.0]},
        {'category': 'book', 'shape': 'box', 'radius_m': 0.145, 'height_m': 0.029, 'mass_kg': 0.45, 'friction': 0.75, 'rgba': [0.28, 0.40, 0.56, 1.0]},
        {'category': 'bowl', 'shape': 'cylinder', 'radius_m': 0.085, 'height_m': 0.077, 'mass_kg': 0.35, 'friction': 0.70, 'rgba': [0.90, 0.88, 0.84, 1.0]},
    ],
}

DISALLOWED_SURFACE_TOKENS = frozenset({'bed', 'lamp', 'light', 'chair', 'seating', 'sofa', 'couch', 'stool'})


def _tokens(text: str | None) -> set[str]:
    return {t for t in re.split(r'[^a-z0-9]+', str(text or '').lower()) if t}


def _safe_name(text: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_]+', '_', str(text)).strip('_')
    if not cleaned:
        return 'clutter'
    if cleaned[0].isdigit():
        cleaned = 'c_' + cleaned
    return cleaned


def _surface_catalog(category: str, entity_id: str = '', room_id: str = '') -> list[dict[str, Any]]:
    toks = _tokens(category) | _tokens(entity_id)
    rtoks = _tokens(room_id)
    if toks & {'counter', 'countertop', 'island'} or ('kitchen' in rtoks and 'table' not in toks):
        return CATALOG_BY_SURFACE['kitchen_counter']
    if 'dining' in toks or ('dining' in rtoks and 'table' in toks):
        return CATALOG_BY_SURFACE['dining_table']
    if 'coffee' in toks or ('living' in rtoks and 'table' in toks):
        return CATALOG_BY_SURFACE['coffee_table']
    if toks & {'desk', 'work'}:
        return CATALOG_BY_SURFACE['desk']
    if toks & {'nightstand', 'bedside'}:
        return CATALOG_BY_SURFACE['nightstand']
    return CATALOG_BY_SURFACE['default']


def _point_on_occupied_cells(
    px: float,
    py: float,
    rad: float,
    origin_xy: list[float] | None,
    cell_size: float | None,
    cell_set: set[tuple[int, int]] | None,
) -> bool:
    """Verify the object footprint center and 4 cardinal perimeter points lie over actual surface cells."""
    if not origin_xy or not cell_size or not cell_set:
        return True
    ox, oy = float(origin_xy[0]), float(origin_xy[1])
    cs = float(cell_size)
    check_r = max(0.0, 0.7 * rad)
    for dx, dy in ((0.0, 0.0), (check_r, 0.0), (-check_r, 0.0), (0.0, check_r), (0.0, -check_r)):
        gx = int(math.floor((px + dx - ox) / cs))
        gy = int(math.floor((py + dy - oy) / cs))
        if (gx, gy) not in cell_set:
            return False
    return True


def _collect_obstacle_boxes(
    surf: dict[str, Any],
    scene_entities: list[dict[str, Any]] | None,
    arch_colliders: list[dict[str, Any]] | None,
) -> list[tuple[float, float, float, float, float, float]]:
    """Collect 3D world AABBs of existing entities/walls that could obstruct objects placed on `surf`."""
    sid = str(surf.get('entity_id') or '')
    x0, y0, x1, y1 = [float(v) for v in surf['bounds_xy_m']]
    z_top = float(surf['z_top_m'])
    obs: list[tuple[float, float, float, float, float, float]] = []

    for ent in scene_entities or []:
        if str(ent.get('entity_id') or '') == sid:
            continue
        boxes = ent.get('colliders') or [{'lo': ent['lo'], 'hi': ent['hi']}]
        for b in boxes:
            lo = b['lo']
            hi = b['hi']
            if hi[2] < z_top - 0.02 or lo[2] > z_top + 0.45:
                continue
            if hi[0] < x0 - 0.20 or lo[0] > x1 + 0.20 or hi[1] < y0 - 0.20 or lo[1] > y1 + 0.20:
                continue
            obs.append((float(lo[0]), float(lo[1]), float(lo[2]), float(hi[0]), float(hi[1]), float(hi[2])))

    for ab in arch_colliders or []:
        if ab.get('kind') == 'floor':
            continue
        lo = ab['lo']
        hi = ab['hi']
        if hi[2] < z_top - 0.02 or lo[2] > z_top + 0.45:
            continue
        if hi[0] < x0 - 0.20 or lo[0] > x1 + 0.20 or hi[1] < y0 - 0.20 or lo[1] > y1 + 0.20:
            continue
        obs.append((float(lo[0]), float(lo[1]), float(lo[2]), float(hi[0]), float(hi[1]), float(hi[2])))

    return obs


def _overlaps_obstacles(
    px: float,
    py: float,
    z_bot: float,
    z_top_obj: float,
    rad: float,
    clearance_m: float,
    obstacles: list[tuple[float, float, float, float, float, float]],
) -> bool:
    r_pad = rad + clearance_m
    for ox0, oy0, oz0, ox1, oy1, oz1 in obstacles:
        if z_top_obj <= oz0 or z_bot >= oz1:
            continue
        if (px + r_pad) > ox0 and (px - r_pad) < ox1 and (py + r_pad) > oy0 and (py - r_pad) < oy1:
            return True
    return False


def populate_support_surfaces(
    support_surfaces: list[dict[str, Any]],
    *,
    scene_entities: list[dict[str, Any]] | None = None,
    arch_colliders: list[dict[str, Any]] | None = None,
    seed: int = 0,
    max_per_surface: int = 5,
    edge_margin_m: float = 0.07,
    clearance_m: float = 0.035,
) -> list[dict[str, Any]]:
    """Deterministically populate horizontal support surfaces with collision-free manipulable objects."""
    rng = np.random.default_rng(int(seed))
    placements: list[dict[str, Any]] = []
    placed_global: list[tuple[float, float, float, float, float]] = []  # (x, y, z_lo, z_hi, rad)

    for sidx, surf in enumerate(support_surfaces):
        surf_toks = _tokens(surf.get('category')) | _tokens(surf.get('entity_id'))
        if surf_toks & DISALLOWED_SURFACE_TOKENS:
            continue
        x0, y0, x1, y1 = [float(v) for v in surf['bounds_xy_m']]
        z_top = float(surf['z_top_m'])
        w, d = (x1 - x0), (y1 - y0)
        if w < 2.0 * edge_margin_m + 0.10 or d < 2.0 * edge_margin_m + 0.10:
            continue

        catalog = _surface_catalog(
            str(surf.get('category', '')),
            entity_id=str(surf.get('entity_id', '')),
            room_id=str(surf.get('room_id', '')),
        )
        target_n = min(max_per_surface, max(1, int(round((w * d) * 3.5))))
        obstacles = _collect_obstacle_boxes(surf, scene_entities, arch_colliders)

        raw_cells = surf.get('occupied_cells')
        cell_set = {(int(c[0]), int(c[1])) for c in raw_cells} if raw_cells else None
        origin_xy = surf.get('cell_origin_xy_m')
        cell_size = surf.get('cell_size_m')

        # Shuffle catalog per surface and draw without replacement first for natural vignette diversity
        perm = rng.permutation(len(catalog))
        for k in range(target_n):
            if k < len(perm):
                spec = catalog[int(perm[k])]
            else:
                spec = catalog[int(rng.integers(0, len(catalog)))]
            rad = float(spec['radius_m'])
            h_m = float(spec['height_m'])
            lo_x = x0 + edge_margin_m + rad
            hi_x = x1 - edge_margin_m - rad
            lo_y = y0 + edge_margin_m + rad
            hi_y = y1 - edge_margin_m - rad
            if lo_x >= hi_x or lo_y >= hi_y:
                continue
            for _ in range(48):
                px = float(rng.uniform(lo_x, hi_x))
                py = float(rng.uniform(lo_y, hi_y))
                if not _point_on_occupied_cells(px, py, rad, origin_xy, cell_size, cell_set):
                    continue
                z_bot = z_top + 0.002
                z_hi_obj = z_bot + h_m
                if _overlaps_obstacles(px, py, z_bot, z_hi_obj, rad, clearance_m, obstacles):
                    continue
                # Cross-surface and same-surface 3D clearance check against all previously placed clutter
                if any(
                    (z_hi_obj > oz0 and z_bot < oz1)
                    and (((px - ox) ** 2 + (py - oy) ** 2) < ((rad + orad + clearance_m) ** 2))
                    for ox, oy, oz0, oz1, orad in placed_global
                ):
                    continue
                placed_global.append((px, py, z_bot, z_hi_obj, rad))
                placements.append({
                    'object_id': f"clutter_{sidx:02d}_{k:02d}_{spec['category']}",
                    'category': spec['category'],
                    'shape': spec.get('shape', 'cylinder'),
                    'surface_entity_id': surf['entity_id'],
                    'room_id': surf.get('room_id', ''),
                    'pos_m': [round(px, 4), round(py, 4), round(z_bot + 0.5 * h_m, 4)],
                    'z_base_m': round(z_top, 4),
                    'variant_seed': int(seed) * 97 + sidx * 13 + k,
                    'yaw_rad': round(float(rng.uniform(-np.pi, np.pi)), 4),
                    'radius_m': rad,
                    'height_m': h_m,
                    'mass_kg': float(spec['mass_kg']),
                    'friction': float(spec['friction']),
                    'rgba': list(spec.get('rgba', [0.75, 0.75, 0.75, 1.0])),
                    'deformable': bool(spec.get('deformable', False)),
                })
                break
    return placements


def inject_clutter_into_mjcf(
    mjcf_path: Path,
    placements: list[dict[str, Any]],
    *,
    deformable_cloth: bool = False,
) -> int:
    """Inject clutter placements as dynamic free-joint rigid bodies (or MuJoCo <flexcomp> cloth) into MJCF."""
    tree = ET.parse(mjcf_path)
    root = tree.getroot()
    wb = root.find('worldbody')
    if wb is None:
        raise ValueError(f'MJCF file missing <worldbody>: {mjcf_path}')

    # Remove previously injected clutter bodies/flexcomps to keep injection idempotent
    for child in list(wb):
        if child.tag in ('body', 'flexcomp') and str(child.attrib.get('name', '')).startswith('clutter_'):
            wb.remove(child)

    added = 0
    for idx, item in enumerate(placements):
        bname = _safe_name(item['object_id'])
        px, py, pz = item['pos_m']
        z_base = float(item.get('z_base_m', pz - 0.5 * float(item['height_m'])))
        yaw = float(item.get('yaw_rad', 0.0))
        qw, qz = math.cos(0.5 * yaw), math.sin(0.5 * yaw)
        fric = float(item.get('friction', 0.75))
        rgba = ' '.join(f'{float(c):.3f}' for c in item.get('rgba', [0.75, 0.75, 0.75, 1.0]))

        if deformable_cloth and bool(item.get('deformable', False)):
            # Real MuJoCo 3.x <flexcomp> 2D deformable cloth sheet for napkins & kitchen towels
            span = max(0.14, float(item['radius_m']) * 1.45)
            nx, ny = 7, 7
            dx = span / max(1, nx - 1)
            fc = ET.SubElement(
                wb,
                'flexcomp',
                {
                    'name': f'{bname}_{idx:02d}',
                    'type': 'grid',
                    'count': f'{nx} {ny} 1',
                    'spacing': f'{dx:.4f} {dx:.4f} 0.012',
                    'pos': f'{px:.5f} {py:.5f} {z_base + 0.015:.5f}',
                    'quat': f'{qw:.5f} 0.00000 0.00000 {qz:.5f}',
                    'dim': '2',
                    'mass': f"{max(0.04, float(item['mass_kg'])):.4f}",
                    'radius': '0.004',
                    'rgba': rgba,
                },
            )
            ET.SubElement(fc, 'contact', {'condim': '3', 'selfcollide': 'none', 'solref': '0.02 1.0', 'friction': f'{fric:.3f} 0.005 0.0001'})
            ET.SubElement(fc, 'edge', {'damping': '0.002'})
            ET.SubElement(fc, 'elasticity', {'young': '60', 'poisson': '0.28', 'damping': '0.0005'})
            added += 1
            continue

        body = ET.SubElement(
            wb,
            'body',
            {
                'name': f'{bname}_{idx:02d}',
                'pos': f'{px:.5f} {py:.5f} {pz:.5f}',
                'quat': f'{qw:.5f} 0.00000 0.00000 {qz:.5f}',
            },
        )
        ET.SubElement(body, 'freejoint', {'name': f'{bname}_{idx:02d}_free'})
        shape = item.get('shape', 'cylinder')
        rad = float(item['radius_m'])
        hh = 0.5 * float(item['height_m'])
        if shape == 'sphere':
            gtype, size = 'sphere', f'{rad:.5f}'
        elif shape == 'box':
            hs = rad / math.sqrt(2.0)
            gtype, size = 'box', f'{hs:.5f} {hs:.5f} {hh:.5f}'
        else:
            gtype, size = 'cylinder', f'{rad:.5f} {hh:.5f}'
        ET.SubElement(
            body,
            'geom',
            {
                'name': f'{bname}_{idx:02d}_geom',
                'type': gtype,
                'size': size,
                'mass': f"{float(item['mass_kg']):.4f}",
                'friction': f'{fric:.3f} 0.005 0.0001',
                'rgba': rgba,
                'contype': '1',
                'conaffinity': '1',
            },
        )
        added += 1

    ET.indent(tree, space='  ')
    tree.write(mjcf_path, encoding='utf-8', xml_declaration=False)
    return added


def inject_clutter_into_usd(usd_path: Path, placements: list[dict[str, Any]], *, use_procedural: bool = True) -> int:
    """Inject clutter placements as dynamic UsdPhysics rigid bodies into an existing OpenUSD stage.

    When `use_procedural=True` (default), authors high-detail multi-part procedural meshes
    (revolved glassware/ceramics, books, tissue boxes, woven cloths) with custom MDL shaders
    and convex-hull collision approximations.
    """
    try:
        from pxr import Gf, Usd, UsdGeom, UsdPhysics
    except ImportError as exc:
        raise RuntimeError('OpenUSD (pxr) is required for --inject-usd') from exc

    stage = Usd.Stage.Open(str(usd_path))
    if stage is None:
        raise RuntimeError(f'Failed to open USD stage: {usd_path}')
    if stage.GetPrimAtPath('/World/Clutter'):
        stage.RemovePrim('/World/Clutter')
    UsdGeom.Xform.Define(stage, '/World/Clutter')

    if use_procedural:
        from procedural_assets import author_procedural_asset_in_stage, build_procedural_asset, ensure_mdl_shaders

        mdl_dir = ensure_mdl_shaders(usd_path.parent)
        tex_dir = usd_path.parent / '_procedural_textures'
        added = 0
        for idx, item in enumerate(placements):
            name = f"{_safe_name(item['object_id'])}_{idx:02d}"
            bpath = f'/World/Clutter/{name}'
            px, py, pz = item['pos_m']
            z_base = float(item.get('z_base_m', pz - 0.5 * float(item['height_m'])))
            yaw = float(item.get('yaw_rad', 0.0))
            vseed = int(item.get('variant_seed', idx))
            asset = build_procedural_asset(str(item['category']), seed=vseed, fallback_to_mug=True)
            author_procedural_asset_in_stage(
                stage,
                bpath,
                asset,
                pos_xyz=(float(px), float(py), z_base + 0.001),
                yaw_rad=yaw,
                mdl_dir=mdl_dir,
                tex_dir=tex_dir,
                looks_prefix='/World/Looks/Clutter',
                opt_pbr=True,
                add_physics=True,
                mass_kg_override=float(item.get('mass_kg', asset.mass_kg)),
                friction_override=float(item.get('friction', asset.friction)),
            )
            added += 1
        stage.GetRootLayer().Save()
        del stage
        return added

    added = 0
    for idx, item in enumerate(placements):
        name = f"{_safe_name(item['object_id'])}_{idx:02d}"
        bpath = f'/World/Clutter/{name}'
        px, py, pz = item['pos_m']
        yaw_deg = math.degrees(float(item.get('yaw_rad', 0.0)))
        rad = float(item['radius_m'])
        h_m = float(item['height_m'])
        shape = item.get('shape', 'cylinder')

        if shape == 'sphere':
            prim_geom = UsdGeom.Sphere.Define(stage, bpath)
            prim_geom.CreateRadiusAttr(rad)
        elif shape == 'box':
            prim_geom = UsdGeom.Cube.Define(stage, bpath)
            prim_geom.CreateSizeAttr(1.0)
            side = rad * math.sqrt(2.0)
        else:
            prim_geom = UsdGeom.Cylinder.Define(stage, bpath)
            prim_geom.CreateRadiusAttr(rad)
            prim_geom.CreateHeightAttr(h_m)
            prim_geom.CreateAxisAttr('Z')

        xf = UsdGeom.Xformable(prim_geom)
        xf.AddTranslateOp().Set(Gf.Vec3d(float(px), float(py), float(pz)))
        if abs(yaw_deg) > 1e-4:
            xf.AddRotateZOp().Set(float(yaw_deg))
        if shape == 'box':
            xf.AddScaleOp().Set(Gf.Vec3f(float(side), float(side), float(h_m)))

        UsdPhysics.RigidBodyAPI.Apply(prim_geom.GetPrim())
        mass_api = UsdPhysics.MassAPI.Apply(prim_geom.GetPrim())
        mass_api.CreateMassAttr(float(item['mass_kg']))
        UsdPhysics.CollisionAPI.Apply(prim_geom.GetPrim())
        added += 1

    stage.GetRootLayer().Save()
    del stage
    return added


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--sim-manifest', required=True, type=Path, help='sim_manifest.json from export_sim_usd.py')
    ap.add_argument('--out', required=True, type=Path, help='output clutter_manifest.json path')
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--max-per-surface', type=int, default=5)
    ap.add_argument('--inject-mjcf', type=Path, default=None, help='optional home_sim.xml to inject dynamic clutter bodies into')
    ap.add_argument('--inject-usd', type=Path, default=None, help='optional scene_physics.usdc to inject dynamic clutter rigid bodies into')
    args = ap.parse_args(argv)
    sim = json.loads(args.sim_manifest.read_text(encoding='utf-8'))
    items = populate_support_surfaces(
        sim.get('support_surfaces', []),
        scene_entities=sim.get('entities'),
        arch_colliders=sim.get('arch_colliders'),
        seed=args.seed,
        max_per_surface=args.max_per_surface,
    )
    mjcf_added = inject_clutter_into_mjcf(args.inject_mjcf, items) if args.inject_mjcf else 0
    usd_added = inject_clutter_into_usd(args.inject_usd, items) if args.inject_usd else 0
    out_obj = {
        'schema': 'robohome.clutter.v2',
        'seed': int(args.seed),
        'n_objects': len(items),
        'n_deformable': sum(1 for x in items if x['deformable']),
        'injected_mjcf': str(args.inject_mjcf) if args.inject_mjcf else None,
        'injected_mjcf_count': mjcf_added,
        'injected_usd': str(args.inject_usd) if args.inject_usd else None,
        'injected_usd_count': usd_added,
        'objects': items,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out_obj, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in out_obj.items() if k != 'objects'}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
