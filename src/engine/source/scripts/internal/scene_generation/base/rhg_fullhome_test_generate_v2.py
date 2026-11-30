from __future__ import annotations

import importlib.util
import json
import math
import os
import random
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

BASE_SCRIPT = Path(os.environ.get('RHG_BASE_GENERATE_V1_SCRIPT', Path(__file__).resolve().with_name('rhg_fullhome_test_generate.py')))
spec = importlib.util.spec_from_file_location('rhg_v1', BASE_SCRIPT)
mod = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(mod)

OUT_ROOT = Path(os.environ.get('RHG_OUT_ROOT', Path(__file__).resolve().parents[1] / 'outputs' / 'rhg_fullhome_asset_test_v2'))
SCENE_COUNT = int(os.environ.get('RHG_TEST_SCENE_COUNT', '5'))
SEED = int(os.environ.get('RHG_TEST_SEED', '20260918'))
mod.OUT_ROOT = OUT_ROOT
mod.RUNTIME_ROOT = OUT_ROOT / 'runtime_derivatives'
mod.RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)

SUPPORT_OVERLAP_ROLES = {('lamp', 'side_table'), ('lamp', 'desk'), ('lamp', 'cabinet'), ('plant', 'side_table')}


def dims_xy(item: dict[str, Any], yaw: float) -> tuple[float, float]:
    dims = item.get('dimensions_m') or [0.6, 0.6, 1.0]
    x = max(0.08, min(float(dims[0]), 4.2))
    y = max(0.08, min(float(dims[1]), 4.2))
    angle = int(round(abs(float(yaw)) / 90.0)) % 2
    if angle == 1:
        return y, x
    return x, y


def box_from(center: tuple[float, float], item: dict[str, Any], yaw: float, clearance: float = 0.06) -> list[float]:
    w, d = dims_xy(item, yaw)
    return [center[0] - w / 2.0 - clearance, center[1] - d / 2.0 - clearance, center[0] + w / 2.0 + clearance, center[1] + d / 2.0 + clearance]


def box_area(box: list[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def intersection(a: list[float], b: list[float]) -> list[float]:
    return [max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])]


def overlap_ratio(a: list[float], b: list[float]) -> float:
    ia = box_area(intersection(a, b))
    if ia <= 0:
        return 0.0
    return ia / max(1e-6, min(box_area(a), box_area(b)))


def room_by_id(plan: dict[str, Any], room_id: str) -> dict[str, Any]:
    for room in plan['rooms']:
        if room['room_id'] == room_id:
            return room
    raise KeyError(room_id)


def bounds(room: dict[str, Any]) -> tuple[float, float, float, float]:
    return tuple(float(v) for v in room['bounds_m'])  # type: ignore[return-value]


def room_center(room: dict[str, Any]) -> tuple[float, float]:
    x0, y0, x1, y1 = bounds(room)
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def clamp_center(room: dict[str, Any], item: dict[str, Any], yaw: float, preferred: tuple[float, float], margin: float = 0.12) -> tuple[float, float] | None:
    x0, y0, x1, y1 = bounds(room)
    w, d = dims_xy(item, yaw)
    min_x = x0 + w / 2.0 + margin
    max_x = x1 - w / 2.0 - margin
    min_y = y0 + d / 2.0 + margin
    max_y = y1 - d / 2.0 - margin
    if min_x > max_x or min_y > max_y:
        return None
    return min(max(preferred[0], min_x), max_x), min(max(preferred[1], min_y), max_y)


def candidate_centers(room: dict[str, Any], item: dict[str, Any], yaw: float, preferred: list[tuple[float, float]], rng: random.Random) -> list[tuple[float, float]]:
    centers: list[tuple[float, float]] = []
    offsets = [(0, 0), (0.35, 0), (-0.35, 0), (0, 0.35), (0, -0.35), (0.65, 0), (-0.65, 0), (0, 0.65), (0, -0.65), (0.55, 0.55), (-0.55, 0.55), (0.55, -0.55), (-0.55, -0.55), (1.0, 0), (-1.0, 0), (0, 1.0), (0, -1.0)]
    for px, py in preferred:
        for dx, dy in offsets:
            c = clamp_center(room, item, yaw, (px + dx, py + dy))
            if c is not None and c not in centers:
                centers.append(c)
    x0, y0, x1, y1 = bounds(room)
    w, d = dims_xy(item, yaw)
    min_x = x0 + w / 2.0 + 0.14
    max_x = x1 - w / 2.0 - 0.14
    min_y = y0 + d / 2.0 + 0.14
    max_y = y1 - d / 2.0 - 0.14
    if min_x <= max_x and min_y <= max_y:
        grid = []
        x = min_x
        while x <= max_x + 1e-6:
            y = min_y
            while y <= max_y + 1e-6:
                grid.append((round(x, 3), round(y, 3)))
                y += 0.45
            x += 0.45
        rng.shuffle(grid)
        for c in grid[:60]:
            if c not in centers:
                centers.append(c)
    return centers


class LayoutBuilder:
    def __init__(self, scene_index: int, plan: dict[str, Any], pools: dict[str, list[dict[str, Any]]], rng: random.Random):
        self.scene_index = scene_index
        self.plan = plan
        self.pools = pools
        self.rng = rng
        self.role_counter: defaultdict[str, int] = defaultdict(int)
        self.pool_cursor: defaultdict[str, int] = defaultdict(int)
        self.used_by_role: defaultdict[str, set[str]] = defaultdict(set)
        self.entities: list[dict[str, Any]] = []
        self.occupied: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
        self.missing: list[str] = []
        self.placement_warnings: list[dict[str, Any]] = []

    def pool(self, pool_key: str) -> list[dict[str, Any]]:
        if pool_key == 'table_lamp':
            small = [item for item in self.pools.get('lamp', []) if float(item.get('dimensions_m', [0, 0, 9])[2]) <= 1.15]
            return small or self.pools.get('lamp', [])
        if pool_key == 'floor_lamp':
            tall = [item for item in self.pools.get('lamp', []) if float(item.get('dimensions_m', [0, 0, 0])[2]) >= 0.85]
            return tall or self.pools.get('lamp', [])
        return self.pools.get(pool_key, [])

    def candidates(self, pool_key: str, output_role: str) -> list[dict[str, Any]]:
        pool = self.pool(pool_key)
        if not pool:
            return []
        start = (self.scene_index * 13 + self.pool_cursor[pool_key] * 5 + len(pool_key)) % len(pool)
        ordered = pool[start:] + pool[:start]
        unused = [item for item in ordered if item['asset_id'] not in self.used_by_role[output_role]]
        return (unused + ordered)[: min(len(pool), 50)]

    def collision_free(self, room_id: str, box: list[float], output_role: str, supported_by: str | None = None) -> bool:
        for other in self.occupied[room_id]:
            if supported_by and other['entity_id'] == supported_by:
                continue
            pair = (output_role, other['role'])
            if pair in SUPPORT_OVERLAP_ROLES or (pair[1], pair[0]) in SUPPORT_OVERLAP_ROLES:
                if supported_by and other['entity_id'] == supported_by:
                    continue
            if overlap_ratio(box, other['box']) > 0.12 and box_area(intersection(box, other['box'])) > 0.035:
                return False
        return True

    def add_entity(self, item: dict[str, Any], room_id: str, output_role: str, center: tuple[float, float], yaw: float, *, suffix: str | None = None, base_z: float = 0.0, supported_by: str | None = None, placement_box: list[float] | None = None, pool_key: str | None = None) -> dict[str, Any]:
        self.role_counter[output_role] += 1
        entity_id = f'{room_id}__{output_role}__{self.role_counter[output_role]:02d}'
        if suffix:
            entity_id += f'__{suffix}'
        out = dict(item)
        out.update({
            'entity_id': entity_id,
            'room_id': room_id,
            'role': output_role,
            'asset_pool_key': pool_key or output_role,
            'center_xy_m': [round(center[0], 3), round(center[1], 3)],
            'base_z_m': round(float(base_z), 3),
            'yaw_deg': float(yaw),
        })
        if supported_by:
            out['supported_by_entity_id'] = supported_by
            out['support_relation'] = 'on_top'
        self.entities.append(out)
        box = placement_box if placement_box is not None else box_from(center, item, yaw)
        self.occupied[room_id].append({'entity_id': entity_id, 'role': output_role, 'box': box, 'item': out})
        self.used_by_role[output_role].add(item['asset_id'])
        self.pool_cursor[pool_key or output_role] += 1
        return self.occupied[room_id][-1]

    def place(self, output_role: str, room_id: str, yaw: float, preferred: list[tuple[float, float]], *, pool_key: str | None = None, suffix: str | None = None, base_z: float = 0.0, supported_by: str | None = None, clearance: float = 0.06, allow_fallback: bool = True) -> dict[str, Any] | None:
        room = room_by_id(self.plan, room_id)
        pkey = pool_key or output_role
        candidates = self.candidates(pkey, output_role)
        if not candidates:
            self.missing.append(f'no_pool:{pkey}->{output_role}')
            return None
        first_fit = None
        for item in candidates:
            repaired = mod.repair_runtime(dict(item))
            centers = candidate_centers(room, repaired, yaw, preferred, self.rng)
            for center in centers:
                box = box_from(center, repaired, yaw, clearance=clearance)
                if self.collision_free(room_id, box, output_role, supported_by=supported_by):
                    return self.add_entity(repaired, room_id, output_role, center, yaw, suffix=suffix, base_z=base_z, supported_by=supported_by, placement_box=box, pool_key=pkey)
            if first_fit is None:
                c = clamp_center(room, repaired, yaw, preferred[0]) if preferred else None
                if c is not None:
                    first_fit = (repaired, c, box_from(c, repaired, yaw, clearance=clearance))
        if allow_fallback and first_fit is not None:
            item, c, box = first_fit
            self.placement_warnings.append({'kind': 'collision_fallback', 'room_id': room_id, 'role': output_role, 'asset_id': item['asset_id']})
            return self.add_entity(item, room_id, output_role, c, yaw, suffix=suffix, base_z=base_z, supported_by=supported_by, placement_box=box, pool_key=pkey)
        self.missing.append(f'cannot_place:{room_id}:{output_role}')
        return None

    def build(self) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
        k = room_by_id(self.plan, 'kitchen')
        d = room_by_id(self.plan, 'dining')
        b = room_by_id(self.plan, 'bath')
        m = room_by_id(self.plan, 'master')
        l = room_by_id(self.plan, 'living')
        g = room_by_id(self.plan, 'guest')
        ba = room_by_id(self.plan, 'balcony')
        kx0, ky0, kx1, ky1 = bounds(k)
        dx0, dy0, dx1, dy1 = bounds(d)
        bx0, by0, bx1, by1 = bounds(b)
        mx0, my0, mx1, my1 = bounds(m)
        lx0, ly0, lx1, ly1 = bounds(l)
        gx0, gy0, gx1, gy1 = bounds(g)
        bax0, bay0, bax1, bay1 = bounds(ba)

        self.place('sink', 'kitchen', 0, [(kx0 + 0.85, ky0 + 0.55), (kx0 + 0.85, ky1 - 0.55)])
        self.place('refrigerator', 'kitchen', 90, [(kx0 + 0.75, ky1 - 0.85), (kx1 - 0.75, ky1 - 0.85)])
        self.place('oven', 'kitchen', 0, [(kx1 - 0.75, ky0 + 0.65), (kx1 - 0.75, ky1 - 0.75)], clearance=0.04)
        self.place('cabinet', 'kitchen', 180, [(kx1 - 0.85, ky1 - 0.65), (kx0 + 0.8, ky1 - 0.65), room_center(k)], clearance=0.04)

        dc = room_center(d)
        table = self.place('dining_table', 'dining', 0, [dc, (dc[0], dc[1] - 0.35), (dc[0], dc[1] + 0.35)], clearance=0.05)
        if table:
            tb = table['box']
            tc = ((tb[0] + tb[2]) / 2.0, (tb[1] + tb[3]) / 2.0)
            chair_pref = [
                (tc[0], tb[1] - 0.42),
                (tc[0], tb[3] + 0.42),
                (tb[0] - 0.42, tc[1]),
                (tb[2] + 0.42, tc[1]),
            ]
            for idx, (pref, yaw) in enumerate(zip(chair_pref, [0, 180, 90, -90])):
                self.place('dining_chair', 'dining', yaw, [pref, dc], suffix=f'ch{idx+1}', clearance=0.04)

        self.place('toilet', 'bath', -90, [(bx1 - 0.8, by0 + 0.75), (bx1 - 0.8, by1 - 0.75)])
        self.place('sink', 'bath', 0, [(bx0 + 0.75, by0 + 0.55), (bx0 + 0.75, by1 - 0.55)])

        mc = room_center(m)
        bed = self.place('bed', 'master', 180, [(mc[0], my1 - 1.25), (mc[0] - 0.35, my1 - 1.35), (mc[0] + 0.35, my1 - 1.35)], clearance=0.06)
        self.place('wardrobe', 'master', 90, [(mx0 + 0.65, my0 + 1.25), (mx0 + 0.65, mc[1]), (mx1 - 0.65, my0 + 1.25)], clearance=0.04)
        side_records = []
        if bed:
            bb = bed['box']
            cy = (bb[1] + bb[3]) / 2.0
            left_pref = (bb[0] - 0.42, min(my1 - 0.75, cy + 0.25))
            right_pref = (bb[2] + 0.42, min(my1 - 0.75, cy + 0.25))
            side_records.append(self.place('side_table', 'master', 180, [left_pref, (mx0 + 0.65, my1 - 0.75)], suffix='left', clearance=0.04))
            side_records.append(self.place('side_table', 'master', 180, [right_pref, (mx1 - 0.65, my1 - 0.75)], suffix='right', clearance=0.04))
        for idx, rec in enumerate([r for r in side_records if r]):
            item = rec['item']
            base_z = min(0.8, max(0.35, float(item.get('dimensions_m', [0, 0, 0.55])[2])))
            center = ((rec['box'][0] + rec['box'][2]) / 2.0, (rec['box'][1] + rec['box'][3]) / 2.0)
            self.place('lamp', 'master', 0, [center], pool_key='table_lamp', suffix=f'table{idx+1}', base_z=base_z, supported_by=rec['entity_id'], clearance=0.01)
        self.place('plant', 'master', 0, [(mx1 - 0.55, my0 + 0.55), (mx0 + 0.55, my0 + 0.55)], clearance=0.03)

        lc = room_center(l)
        sofa = self.place('sofa', 'living', -90, [(lx1 - 0.95, lc[1] + 0.25), (lx1 - 1.05, lc[1] - 0.35)], clearance=0.06)
        if sofa:
            sb = sofa['box']
            self.place('coffee_table', 'living', 0, [(sb[0] - 0.85, (sb[1] + sb[3]) / 2.0), (lc[0], lc[1])], clearance=0.05)
        self.place('cabinet', 'living', 90, [(lx0 + 0.75, lc[1] + 0.1), (lx0 + 0.75, ly0 + 0.9)], clearance=0.04)
        self.place('side_table', 'living', 0, [(lx1 - 0.75, ly0 + 0.85), (lx1 - 0.75, ly1 - 0.9)], clearance=0.04)
        self.place('lamp', 'living', 0, [(lx1 - 0.55, ly0 + 0.55), (lx1 - 0.55, ly1 - 0.75)], pool_key='floor_lamp', clearance=0.04)
        self.place('plant', 'living', 0, [(lx0 + 0.6, ly1 - 0.6), (lx1 - 0.6, ly1 - 0.6)], clearance=0.03)
        self.place('plant', 'living', 0, [(lx1 - 0.6, ly1 - 0.6), (lx0 + 0.6, ly0 + 0.6)], clearance=0.03)

        gc = room_center(g)
        self.place('bed', 'guest', -90, [(gx1 - 1.25, gc[1] + 0.45), (gx1 - 1.15, gy1 - 1.25)], clearance=0.06)
        self.place('wardrobe', 'guest', 90, [(gx0 + 0.65, gy1 - 0.8), (gx0 + 0.65, gy0 + 1.0)], clearance=0.04)
        desk = self.place('desk', 'guest', 0, [(gx0 + 0.95, gy0 + 0.85), (gx0 + 1.05, gy1 - 0.9)], clearance=0.05)
        if desk:
            db = desk['box']
            self.place('dining_chair', 'guest', 180, [((db[0] + db[2]) / 2.0, db[3] + 0.42), ((db[0] + db[2]) / 2.0, db[1] - 0.42)], clearance=0.04)
            center = ((db[0] + db[2]) / 2.0, (db[1] + db[3]) / 2.0)
            base_z = min(0.85, max(0.55, float(desk['item'].get('dimensions_m', [0, 0, 0.72])[2])))
            self.place('lamp', 'guest', 0, [center], pool_key='table_lamp', base_z=base_z, supported_by=desk['entity_id'], clearance=0.01)
        self.place('plant', 'guest', 0, [(gx0 + 0.55, gy0 + 0.55), (gx1 - 0.55, gy0 + 0.55)], clearance=0.03)

        bac = room_center(ba)
        patio_table = self.place('side_table', 'balcony', 0, [bac], clearance=0.04)
        self.place('armchair', 'balcony', 90, [(bac[0] - 0.85, bac[1]), (bax0 + 0.65, bac[1])], clearance=0.04)
        self.place('plant', 'balcony', 0, [(bax0 + 0.45, bay0 + 0.45), (bax0 + 0.45, bay1 - 0.45)], clearance=0.03)
        self.place('plant', 'balcony', 0, [(bax1 - 0.45, bay1 - 0.45), (bax1 - 0.45, bay0 + 0.45)], clearance=0.03)
        return self.entities, self.missing, self.placement_warnings


def build_scene(scene_index: int, pools: dict[str, list[dict[str, Any]]], rng: random.Random) -> dict[str, Any]:
    scene_id = f'fullhome_asset_v2_{scene_index:03d}'
    plan = mod.floor_plan(scene_index, rng)
    builder = LayoutBuilder(scene_index, plan, pools, rng)
    entities, missing, warnings = builder.build()
    completeness = mod.room_completeness(plan, entities)
    return {
        'schema': 'robohousegen.fullhome_asset_diversity_test.v2',
        'scene_id': scene_id,
        'seed': SEED + scene_index,
        'source': 'footprint-aware residential full-home chain smoke-test; wall_thickness_0.20m',
        'floor_plan': plan,
        'entities': entities,
        'room_completeness': completeness,
        'selection_missing': missing,
        'placement_warnings': warnings,
    }


def main() -> None:
    started = time.perf_counter()
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    pools = mod.load_pools()
    scene_reports = []
    all_entities = []
    for scene_index in range(SCENE_COUNT):
        manifest = build_scene(scene_index, pools, rng)
        scene_dir = OUT_ROOT / manifest['scene_id']
        scene_dir.mkdir(parents=True, exist_ok=True)
        path = scene_dir / 'composition_manifest.runtime.json'
        path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        all_entities.extend(manifest['entities'])
        scene_reports.append({
            'scene_id': manifest['scene_id'],
            'scene_dir': str(scene_dir),
            'manifest': str(path),
            'entity_count': len(manifest['entities']),
            'room_completeness_passed': manifest['room_completeness']['passed'],
            'selection_missing': manifest['selection_missing'],
            'placement_warning_count': len(manifest.get('placement_warnings', [])),
        })
    by_role = defaultdict(list)
    for item in all_entities:
        by_role[item['role']].append(item['asset_id'])
    reuse_summary = {
        role: {
            'placements': len(asset_ids),
            'unique_asset_ids': len(set(asset_ids)),
            'reuse_ratio_unique_over_placements': round(len(set(asset_ids)) / max(1, len(asset_ids)), 3),
        }
        for role, asset_ids in sorted(by_role.items())
    }
    report = {
        'schema': 'robohousegen.fullhome_asset_diversity_test.selection_report.v2',
        'output_root': str(OUT_ROOT),
        'scene_count': SCENE_COUNT,
        'seed': SEED,
        'wall_thickness_m': mod.WALL_THICKNESS_M,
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
    }, indent=2, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
