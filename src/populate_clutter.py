"""Support-surface small manipulable object populator for RoboHome scenes.

Addresses sparse countertops, dining tables, and coffee tables by deterministically placing
collision-checked small household objects (cups, bowls, bottles, plates, fruits, folded
towels, remotes) with physical mass, friction, and category metadata.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np


CATALOG_BY_SURFACE: dict[str, list[dict[str, Any]]] = {
    'kitchen_counter': [
        {'category': 'mug', 'radius_m': 0.045, 'height_m': 0.10, 'mass_kg': 0.28, 'friction': 0.75},
        {'category': 'bottle', 'radius_m': 0.040, 'height_m': 0.23, 'mass_kg': 0.55, 'friction': 0.65},
        {'category': 'bowl', 'radius_m': 0.085, 'height_m': 0.075, 'mass_kg': 0.35, 'friction': 0.70},
        {'category': 'apple', 'radius_m': 0.042, 'height_m': 0.080, 'mass_kg': 0.18, 'friction': 0.80},
        {'category': 'kitchen_towel', 'radius_m': 0.11, 'height_m': 0.015, 'mass_kg': 0.12, 'friction': 0.90, 'deformable': True},
    ],
    'dining_table': [
        {'category': 'plate', 'radius_m': 0.125, 'height_m': 0.025, 'mass_kg': 0.42, 'friction': 0.70},
        {'category': 'cup', 'radius_m': 0.040, 'height_m': 0.11, 'mass_kg': 0.20, 'friction': 0.72},
        {'category': 'bottle', 'radius_m': 0.042, 'height_m': 0.25, 'mass_kg': 0.65, 'friction': 0.65},
        {'category': 'napkin', 'radius_m': 0.095, 'height_m': 0.010, 'mass_kg': 0.06, 'friction': 0.92, 'deformable': True},
    ],
    'coffee_table': [
        {'category': 'remote', 'radius_m': 0.055, 'height_m': 0.022, 'mass_kg': 0.11, 'friction': 0.78},
        {'category': 'mug', 'radius_m': 0.045, 'height_m': 0.095, 'mass_kg': 0.26, 'friction': 0.75},
        {'category': 'book', 'radius_m': 0.11, 'height_m': 0.028, 'mass_kg': 0.45, 'friction': 0.75},
        {'category': 'tissue_box', 'radius_m': 0.10, 'height_m': 0.09, 'mass_kg': 0.22, 'friction': 0.80},
    ],
    'desk': [
        {'category': 'mug', 'radius_m': 0.045, 'height_m': 0.095, 'mass_kg': 0.26, 'friction': 0.75},
        {'category': 'notebook', 'radius_m': 0.12, 'height_m': 0.018, 'mass_kg': 0.32, 'friction': 0.75},
        {'category': 'pen_holder', 'radius_m': 0.045, 'height_m': 0.11, 'mass_kg': 0.24, 'friction': 0.80},
    ],
    'default': [
        {'category': 'bottle', 'radius_m': 0.040, 'height_m': 0.22, 'mass_kg': 0.45, 'friction': 0.65},
        {'category': 'cup', 'radius_m': 0.040, 'height_m': 0.10, 'mass_kg': 0.22, 'friction': 0.72},
        {'category': 'bowl', 'radius_m': 0.080, 'height_m': 0.070, 'mass_kg': 0.30, 'friction': 0.70},
    ],
}


def _surface_catalog(category: str) -> list[dict[str, Any]]:
    cat = (category or '').lower()
    for key in ('kitchen_counter', 'dining_table', 'coffee_table', 'desk'):
        if key in cat or key.split('_')[0] in cat:
            return CATALOG_BY_SURFACE[key]
    return CATALOG_BY_SURFACE['default']


def populate_support_surfaces(
    support_surfaces: list[dict[str, Any]],
    *,
    seed: int = 0,
    max_per_surface: int = 5,
    edge_margin_m: float = 0.07,
    clearance_m: float = 0.035,
) -> list[dict[str, Any]]:
    """Deterministically populate horizontal support surfaces with collision-free small objects."""
    rng = np.random.default_rng(int(seed))
    placements: list[dict[str, Any]] = []

    for sidx, surf in enumerate(support_surfaces):
        x0, y0, x1, y1 = [float(v) for v in surf['bounds_xy_m']]
        z_top = float(surf['z_top_m'])
        w, d = (x1 - x0), (y1 - y0)
        if w < 2.0 * edge_margin_m + 0.10 or d < 2.0 * edge_margin_m + 0.10:
            continue
        catalog = _surface_catalog(str(surf.get('category', '')))
        target_n = min(max_per_surface, max(1, int(round((w * d) * 3.5))))
        placed_local: list[tuple[float, float, float]] = []

        for k in range(target_n):
            spec = catalog[int(rng.integers(0, len(catalog)))]
            rad = float(spec['radius_m'])
            lo_x = x0 + edge_margin_m + rad
            hi_x = x1 - edge_margin_m - rad
            lo_y = y0 + edge_margin_m + rad
            hi_y = y1 - edge_margin_m - rad
            if lo_x >= hi_x or lo_y >= hi_y:
                continue
            for _ in range(32):
                px = float(rng.uniform(lo_x, hi_x))
                py = float(rng.uniform(lo_y, hi_y))
                if all(((px - ox) ** 2 + (py - oy) ** 2) >= ((rad + orad + clearance_m) ** 2) for ox, oy, orad in placed_local):
                    placed_local.append((px, py, rad))
                    placements.append({
                        'object_id': f"clutter_{sidx:02d}_{k:02d}_{spec['category']}",
                        'category': spec['category'],
                        'surface_entity_id': surf['entity_id'],
                        'room_id': surf.get('room_id', ''),
                        'pos_m': [round(px, 4), round(py, 4), round(z_top + 0.5 * float(spec['height_m']), 4)],
                        'yaw_rad': round(float(rng.uniform(-np.pi, np.pi)), 4),
                        'radius_m': rad,
                        'height_m': float(spec['height_m']),
                        'mass_kg': float(spec['mass_kg']),
                        'friction': float(spec['friction']),
                        'deformable': bool(spec.get('deformable', False)),
                    })
                    break
    return placements


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--sim-manifest', required=True, type=Path, help='sim_manifest.json from export_sim_usd.py')
    ap.add_argument('--out', required=True, type=Path, help='output clutter_manifest.json path')
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--max-per-surface', type=int, default=5)
    args = ap.parse_args(argv)
    sim = json.loads(args.sim_manifest.read_text(encoding='utf-8'))
    items = populate_support_surfaces(
        sim.get('support_surfaces', []),
        seed=args.seed,
        max_per_surface=args.max_per_surface,
    )
    out_obj = {
        'schema': 'robohome.clutter.v1',
        'seed': int(args.seed),
        'n_objects': len(items),
        'n_deformable': sum(1 for x in items if x['deformable']),
        'objects': items,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out_obj, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in out_obj.items() if k != 'objects'}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
