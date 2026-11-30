from __future__ import annotations

import hashlib
import json
import math
import os
import random
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(os.environ.get('RHG_ROBOHOUSEGEN_ROOT', Path(__file__).resolve().parents[1]))
if PROJECT_ROOT.exists() and str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
try:
    from packages.asset_registry.runtime_repair import repair_basisu_glb_for_blender
except Exception:
    def repair_basisu_glb_for_blender(source: Path, dest: Path, **_: Any) -> dict[str, Any]:
        dest.write_bytes(source.read_bytes())
        return {"status": "copied_without_runtime_repair", "source": str(source), "dest": str(dest)}

INDEX = Path(os.environ.get('RHG_ASSET_INDEX', PROJECT_ROOT / 'inputs/asset_descriptor_index.sqlite3'))
OUT_ROOT = Path(os.environ.get('RHG_OUT_ROOT', Path(__file__).resolve().parents[1] / 'outputs' / 'rhg_fullhome_asset_test_v1'))
RUNTIME_ROOT = OUT_ROOT / 'runtime_derivatives'
KTX_TOOL = Path(os.environ.get('RHG_KTX_TOOL', 'ktx'))
SCENE_COUNT = int(os.environ.get('RHG_TEST_SCENE_COUNT', '5'))
SEED = int(os.environ.get('RHG_TEST_SEED', '20260917'))
WALL_THICKNESS_M = 0.20
WALL_HEIGHT_M = 1.35

ROLE_CFG = {
    'bed': dict(cats=['bed'], min_area=1.5, max_area=6.5, min_h=0.25, max_h=2.2, limit=40,
                neg=['hospital','medical','delivery','pet','dog','cat','sun lounger','pool','bunk']),
    'sofa': dict(cats=['sofa'], min_area=0.8, max_area=7.0, min_h=0.3, max_h=2.2, limit=40, neg=['bench']),
    'armchair': dict(cats=['armchair','chair'], min_area=0.18, max_area=1.8, min_h=0.3, max_h=2.0, limit=40,
                    neg=['office','gaming','wheelchair','stool','bar stool']),
    'wardrobe': dict(cats=['wardrobe','cabinet'], min_area=0.25, max_area=4.5, min_h=0.9, max_h=3.0, limit=50,
                     neg=['shoe','tv','sink','toilet','oven']),
    'dining_table': dict(cats=['table'], min_area=0.55, max_area=5.0, min_h=0.45, max_h=1.35, limit=50,
                         neg=['knife','dishwasher','stove','range hood','sink','toilet','plant','lamp','coffee','side','desk']),
    'dining_chair': dict(cats=['chair'], min_area=0.12, max_area=1.2, min_h=0.35, max_h=1.7, limit=60,
                         neg=['office','gaming','wheel','wheelchair','bar stool','stool','armchair']),
    'coffee_table': dict(cats=['coffee table','table'], min_area=0.18, max_area=2.5, min_h=0.18, max_h=0.85, limit=50,
                         neg=['knife','dishwasher','stove','sink','toilet','plant','lamp','dining','desk']),
    'side_table': dict(cats=['side table','nightstand','table'], min_area=0.05, max_area=1.2, min_h=0.20, max_h=1.1, limit=50,
                       neg=['knife','dishwasher','stove','sink','toilet','dining','desk']),
    'cabinet': dict(cats=['cabinet'], min_area=0.15, max_area=4.0, min_h=0.3, max_h=2.5, limit=60,
                    neg=['sink','toilet','oven','refrigerator']),
    'sink': dict(cats=['sink'], min_area=0.08, max_area=1.8, min_h=0.2, max_h=1.7, limit=40, neg=[]),
    'toilet': dict(cats=['toilet'], min_area=0.08, max_area=1.8, min_h=0.2, max_h=1.8, limit=30, neg=[]),
    'plant': dict(cats=['plant','potted plant'], min_area=0.01, max_area=2.5, min_h=0.05, max_h=3.0, limit=80, neg=[]),
    'lamp': dict(cats=['lamp'], min_area=0.01, max_area=1.6, min_h=0.08, max_h=2.6, limit=80, neg=[]),
    'refrigerator': dict(cats=['refrigerator','fridge'], min_area=0.2, max_area=2.0, min_h=0.8, max_h=2.6, limit=30, neg=['toy','miniature']),
    'oven': dict(cats=['oven'], min_area=0.1, max_area=2.0, min_h=0.2, max_h=1.8, limit=30, neg=['toy']),
    'desk': dict(cats=['desk','table'], min_area=0.25, max_area=3.0, min_h=0.45, max_h=1.3, limit=40,
                 neg=['knife','dishwasher','stove','sink','toilet','plant','lamp','coffee','side']),
}

REQUIRED_BY_ROOM = {
    'master_bedroom': {'bed', 'wardrobe', 'side_table', 'lamp'},
    'guest_bedroom': {'bed', 'wardrobe', 'desk', 'dining_chair'},
    'living_room': {'sofa', 'coffee_table', 'cabinet', 'plant'},
    'dining_room': {'dining_table', 'dining_chair'},
    'kitchen': {'sink', 'refrigerator', 'oven', 'cabinet'},
    'bathroom': {'toilet', 'sink'},
    'balcony': {'plant'},
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def dims_from(desc: dict[str, Any]) -> list[float] | None:
    dims = desc.get('native_bbox_m') or desc.get('dimensions_m') or desc.get('bbox_m')
    if isinstance(dims, dict):
        dims = [dims.get('x') or dims.get('width'), dims.get('y') or dims.get('depth'), dims.get('z') or dims.get('height')]
    if not (isinstance(dims, list) and len(dims) >= 3):
        for key in ('visual_footprint_polygon_m', 'collision_footprint_polygon_m'):
            poly = desc.get(key)
            if isinstance(poly, list) and poly:
                xs = [p[0] for p in poly if isinstance(p, list) and len(p) >= 2]
                ys = [p[1] for p in poly if isinstance(p, list) and len(p) >= 2]
                height = desc.get('height_m') or desc.get('native_height_m') or desc.get('support_height_m') or 1.0
                if xs and ys:
                    dims = [max(xs) - min(xs), max(ys) - min(ys), height]
                    break
    if not (isinstance(dims, list) and len(dims) >= 3):
        return None
    try:
        result = [float(dims[0]), float(dims[1]), float(dims[2])]
    except Exception:
        return None
    if any(not math.isfinite(value) or value <= 0 for value in result):
        return None
    return result


def text_blob(desc: dict[str, Any], row: sqlite3.Row) -> str:
    values: list[str] = []
    for key in ('asset_id', 'display_name', 'category', 'subcategory', 'source', 'tags', 'synonyms'):
        value = desc.get(key)
        if isinstance(value, list):
            values.extend(str(item) for item in value)
        elif value is not None:
            values.append(str(value))
    for key in ('asset_id', 'source', 'category', 'support_type'):
        if row[key] is not None:
            values.append(str(row[key]))
    return ' '.join(values).lower()


def front_axis(desc: dict[str, Any]) -> str:
    for key in ('functional_front_axis', 'front_axis', 'canonical_front_axis'):
        value = desc.get(key)
        if value in ('+X', '-X', '+Y', '-Y'):
            return value
    return '+Y'


def canonical_transform(desc: dict[str, Any]) -> list[float]:
    value = desc.get('canonical_transform')
    if isinstance(value, list) and len(value) >= 16:
        try:
            return [float(item) for item in value[:16]]
        except Exception:
            pass
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def load_pools() -> dict[str, list[dict[str, Any]]]:
    conn = sqlite3.connect(INDEX)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "select asset_id, asset_sha256, source, category, support_type, quality_overall, canonical_path, descriptor_json "
        "from asset_descriptors where status='ACTIVE' order by quality_overall desc"
    ).fetchall()
    pools: dict[str, list[dict[str, Any]]] = {}
    for role, cfg in ROLE_CFG.items():
        cats = [item.lower() for item in cfg['cats']]
        neg = [item.lower() for item in cfg.get('neg', [])]
        pool: list[dict[str, Any]] = []
        for row in rows:
            try:
                desc = json.loads(row['descriptor_json'])
            except Exception:
                continue
            blob = text_blob(desc, row)
            category = str(row['category'] or desc.get('category') or '').lower()
            if not any(cat in category or cat in blob for cat in cats):
                continue
            if any(item in blob for item in neg):
                continue
            path = Path(row['canonical_path'] or desc.get('canonical_path') or '')
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix not in ('.glb', '.gltf', '.usd', '.usda', '.usdc'):
                continue
            dims = dims_from(desc)
            if not dims:
                continue
            area = dims[0] * dims[1]
            if not (cfg['min_area'] <= area <= cfg['max_area'] and cfg['min_h'] <= dims[2] <= cfg['max_h']):
                continue
            pool.append({
                'role': role,
                'asset_id': row['asset_id'],
                'asset_sha256': row['asset_sha256'],
                'source': row['source'],
                'category': row['category'],
                'quality_overall': row['quality_overall'],
                'canonical_path': str(path),
                'suffix': suffix,
                'dimensions_m': dims,
                'canonical_transform': canonical_transform(desc),
                'canonical_front_axis': front_axis(desc),
            })
            if len(pool) >= cfg['limit']:
                break
        pools[role] = pool
    return pools


def repair_runtime(item: dict[str, Any]) -> dict[str, Any]:
    source = Path(item['canonical_path'])
    if source.suffix.casefold() == '.glb' and b'KHR_texture_basisu' in source.read_bytes():
        digest = item['asset_sha256']
        dest_dir = RUNTIME_ROOT / digest[:2] / digest
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / 'asset.blender-compatible.glb'
        if dest.exists():
            report = {
                'repair': 'KHR_texture_basisu_embedded_KTX2_to_PNG',
                'runtime_path': str(dest),
                'runtime_sha256': sha256(dest),
                'reused_existing_runtime_derivative': True,
            }
        else:
            report = repair_basisu_glb_for_blender(source, dest, ktx_cli=KTX_TOOL)
        item = dict(item)
        runtime_path = Path(report.get('runtime_path') or report.get('dest') or dest)
        item['runtime_path'] = str(runtime_path)
        item['runtime_sha256'] = report.get('runtime_sha256') or sha256(runtime_path)
        item['runtime_repair'] = report.get('repair') or report.get('status') or 'KHR_texture_basisu_runtime_repair'
    return item


def floor_plan(scene_index: int, rng: random.Random) -> dict[str, Any]:
    left = round(rng.uniform(3.65, 4.35), 2)
    mid = round(rng.uniform(4.15, 4.85), 2)
    right = round(rng.uniform(3.35, 4.15), 2)
    bottom = round(rng.uniform(3.0, 3.35), 2)
    top = round(rng.uniform(5.0, 5.75), 2)
    balcony_depth = round(rng.uniform(1.2, 1.65), 2)
    x0 = 0.0
    x1 = left
    x2 = left + mid
    x3 = left + mid + right
    y0 = 0.0
    y1 = bottom
    y2 = bottom + top
    rooms = [
        {'room_id': 'kitchen', 'room_type': 'kitchen', 'bounds_m': [x0, y0, x1, y1]},
        {'room_id': 'dining', 'room_type': 'dining_room', 'bounds_m': [x1, y0, x2, y1]},
        {'room_id': 'bath', 'room_type': 'bathroom', 'bounds_m': [x2, y0, x3, y1]},
        {'room_id': 'master', 'room_type': 'master_bedroom', 'bounds_m': [x0, y1, x1, y2]},
        {'room_id': 'living', 'room_type': 'living_room', 'bounds_m': [x1, y1, x2, y2]},
        {'room_id': 'guest', 'room_type': 'guest_bedroom', 'bounds_m': [x2, y1, x3, y2]},
        {'room_id': 'balcony', 'room_type': 'balcony', 'bounds_m': [x1 + 0.45, y2, x2 - 0.45, y2 + balcony_depth]},
    ]
    if scene_index % 2 == 1:
        # Mirror left/right for outline variation while keeping dimensions residential.
        width = x3
        for room in rooms:
            a, b, c, d = room['bounds_m']
            room['bounds_m'] = [round(width - c, 2), b, round(width - a, 2), d]
    return {
        'plan_id': f'residential_2b1b_open_living_{scene_index:03d}',
        'rooms': rooms,
        'open_room_type_pairs': [
            ['kitchen', 'dining_room'],
            ['dining_room', 'living_room'],
        ],
        'wall_thickness_m': WALL_THICKNESS_M,
        'wall_height_m': WALL_HEIGHT_M,
    }


def rect(plan: dict[str, Any], room_id: str) -> tuple[float, float, float, float]:
    for room in plan['rooms']:
        if room['room_id'] == room_id:
            return tuple(float(v) for v in room['bounds_m'])  # type: ignore[return-value]
    raise KeyError(room_id)


def center(bounds: tuple[float, float, float, float]) -> tuple[float, float]:
    return (bounds[0] + bounds[2]) / 2.0, (bounds[1] + bounds[3]) / 2.0


def build_entities(scene_index: int, plan: dict[str, Any], pools: dict[str, list[dict[str, Any]]]) -> tuple[list[dict[str, Any]], list[str]]:
    role_counters: defaultdict[str, int] = defaultdict(int)
    missing: list[str] = []
    entities: list[dict[str, Any]] = []

    def choose(role: str) -> dict[str, Any] | None:
        pool = pools.get(role) or []
        if not pool:
            missing.append(f'no_pool:{role}')
            return None
        idx = (scene_index * 11 + role_counters[role] * 7 + len(role)) % len(pool)
        role_counters[role] += 1
        return repair_runtime(pool[idx])

    def add(role: str, room_id: str, xy: tuple[float, float], yaw: float, suffix: str | None = None) -> None:
        asset = choose(role)
        if asset is None:
            return
        item = dict(asset)
        occurrence = role_counters[role]
        entity_id = f'{room_id}__{role}__{occurrence:02d}'
        if suffix:
            entity_id += f'__{suffix}'
        item.update({
            'entity_id': entity_id,
            'room_id': room_id,
            'role': role,
            'center_xy_m': [round(float(xy[0]), 3), round(float(xy[1]), 3)],
            'base_z_m': 0.0,
            'yaw_deg': float(yaw),
        })
        entities.append(item)

    k = rect(plan, 'kitchen')
    d = rect(plan, 'dining')
    b = rect(plan, 'bath')
    m = rect(plan, 'master')
    l = rect(plan, 'living')
    g = rect(plan, 'guest')
    ba = rect(plan, 'balcony')

    add('sink', 'kitchen', (k[0] + 0.75, k[1] + 0.55), 0)
    add('refrigerator', 'kitchen', (k[0] + 0.75, k[3] - 0.75), 90)
    add('oven', 'kitchen', (k[2] - 0.8, k[1] + 0.6), 0)
    add('cabinet', 'kitchen', (k[2] - 0.95, k[3] - 0.65), 180)

    dc = center(d)
    add('dining_table', 'dining', dc, 0)
    for idx, (dx, dy, yaw) in enumerate([(0, -1.0, 0), (0, 1.0, 180), (-1.0, 0, 90), (1.0, 0, -90)]):
        add('dining_chair', 'dining', (dc[0] + dx, dc[1] + dy), yaw, f'ch{idx+1}')

    add('toilet', 'bath', (b[2] - 0.75, b[1] + 0.75), -90)
    add('sink', 'bath', (b[0] + 0.75, b[1] + 0.55), 0)

    mc = center(m)
    add('bed', 'master', (mc[0], m[3] - 1.25), 180)
    add('wardrobe', 'master', (m[0] + 0.65, mc[1]), 90)
    add('side_table', 'master', (mc[0] - 1.15, m[3] - 0.55), 180, 'left')
    add('side_table', 'master', (mc[0] + 1.15, m[3] - 0.55), 180, 'right')
    add('lamp', 'master', (mc[0] - 1.15, m[3] - 0.35), 180, 'left')
    add('plant', 'master', (m[2] - 0.55, m[1] + 0.55), 0)

    lc = center(l)
    add('sofa', 'living', (l[2] - 0.95, lc[1] + 0.25), -90)
    add('coffee_table', 'living', (lc[0] + 0.15, lc[1] + 0.1), 0)
    add('cabinet', 'living', (l[0] + 0.75, lc[1] + 0.1), 90)
    add('side_table', 'living', (l[2] - 0.95, lc[1] - 1.25), 0)
    add('lamp', 'living', (l[2] - 0.6, lc[1] - 1.55), 0)
    add('plant', 'living', (l[0] + 0.65, l[3] - 0.65), 0)
    add('plant', 'living', (l[2] - 0.65, l[3] - 0.65), 0)

    gc = center(g)
    add('bed', 'guest', (g[2] - 1.25, gc[1] + 0.45), -90)
    add('wardrobe', 'guest', (g[0] + 0.65, g[3] - 0.8), 90)
    add('desk', 'guest', (g[0] + 0.9, g[1] + 0.8), 0)
    add('dining_chair', 'guest', (g[0] + 0.9, g[1] + 1.45), 180)
    add('lamp', 'guest', (g[2] - 0.55, g[1] + 0.55), 0)
    add('plant', 'guest', (g[0] + 0.55, g[1] + 0.55), 0)

    bac = center(ba)
    add('side_table', 'balcony', (bac[0], bac[1]), 0)
    add('armchair', 'balcony', (bac[0] - 0.85, bac[1]), 90)
    add('plant', 'balcony', (ba[0] + 0.45, ba[1] + 0.45), 0)
    add('plant', 'balcony', (ba[2] - 0.45, ba[3] - 0.45), 0)
    return entities, missing


def room_completeness(plan: dict[str, Any], entities: list[dict[str, Any]]) -> dict[str, Any]:
    roles_by_room: defaultdict[str, set[str]] = defaultdict(set)
    for item in entities:
        roles_by_room[item['room_id']].add(item['role'])
    rooms = []
    passed = True
    for room in plan['rooms']:
        required = REQUIRED_BY_ROOM.get(room['room_type'], set())
        actual = roles_by_room[room['room_id']]
        missing = sorted(required - actual)
        if missing:
            passed = False
        rooms.append({
            'room_id': room['room_id'],
            'room_type': room['room_type'],
            'required_roles': sorted(required),
            'actual_roles': sorted(actual),
            'missing_roles': missing,
            'passed': not missing,
        })
    return {'passed': passed, 'rooms': rooms}


def main() -> None:
    started = time.perf_counter()
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    pools = load_pools()
    pool_summary = {
        role: {
            'candidate_count': len(pool),
            'sources': sorted({item['source'] for item in pool}),
            'suffixes': sorted({item['suffix'] for item in pool}),
            'top_asset_ids': [item['asset_id'] for item in pool[:5]],
        }
        for role, pool in pools.items()
    }
    scene_reports = []
    all_entities: list[dict[str, Any]] = []
    for scene_index in range(SCENE_COUNT):
        scene_id = f'fullhome_asset_v1_{scene_index:03d}'
        scene_dir = OUT_ROOT / scene_id
        scene_dir.mkdir(parents=True, exist_ok=True)
        plan = floor_plan(scene_index, rng)
        entities, missing_selection = build_entities(scene_index, plan, pools)
        completeness = room_completeness(plan, entities)
        manifest = {
            'schema': 'robohousegen.fullhome_asset_diversity_test.v1',
            'scene_id': scene_id,
            'seed': SEED + scene_index,
            'source': 'rplan-constrained-chain-smoke-test; residential dimensions; wall_thickness_0.20m',
            'floor_plan': plan,
            'entities': entities,
            'room_completeness': completeness,
            'selection_missing': missing_selection,
        }
        path = scene_dir / 'composition_manifest.runtime.json'
        path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        all_entities.extend(entities)
        scene_reports.append({
            'scene_id': scene_id,
            'scene_dir': str(scene_dir),
            'manifest': str(path),
            'entity_count': len(entities),
            'room_completeness_passed': completeness['passed'],
            'selection_missing': missing_selection,
        })
    by_role: defaultdict[str, list[str]] = defaultdict(list)
    for item in all_entities:
        by_role[item['role']].append(item['asset_id'])
    reuse_summary = {
        role: {
            'placements': len(asset_ids),
            'unique_asset_ids': len(set(asset_ids)),
            'reuse_ratio_unique_over_placements': round(len(set(asset_ids)) / max(1, len(asset_ids)), 3),
            'sample_asset_ids': sorted(set(asset_ids))[:8],
        }
        for role, asset_ids in sorted(by_role.items())
    }
    report = {
        'schema': 'robohousegen.fullhome_asset_diversity_test.selection_report.v1',
        'output_root': str(OUT_ROOT),
        'scene_count': SCENE_COUNT,
        'seed': SEED,
        'asset_index': str(INDEX),
        'ktx_tool': str(KTX_TOOL),
        'wall_thickness_m': WALL_THICKNESS_M,
        'wall_height_m': WALL_HEIGHT_M,
        'pool_summary': pool_summary,
        'scene_reports': scene_reports,
        'asset_reuse_summary': reuse_summary,
        'elapsed_s': round(time.perf_counter() - started, 3),
    }
    (OUT_ROOT / 'selection_report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({
        'output_root': str(OUT_ROOT),
        'scene_count': SCENE_COUNT,
        'selection_elapsed_s': report['elapsed_s'],
        'scenes': scene_reports,
        'pool_candidate_counts': {role: info['candidate_count'] for role, info in pool_summary.items()},
    }, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
