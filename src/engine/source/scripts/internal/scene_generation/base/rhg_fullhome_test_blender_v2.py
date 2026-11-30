from __future__ import annotations

import importlib.util
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import bpy
from mathutils import Vector

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMPOSER_PATH = Path(__import__('os').environ.get('RHG_BLENDER_COMPOSER_PATH', Path(__file__).resolve().with_name('blender_compose_asset_first_scene.py')))
SCRIPT_ROOT = str(COMPOSER_PATH.parent)
if SCRIPT_ROOT not in sys.path:
    sys.path.insert(0, SCRIPT_ROOT)
spec = importlib.util.spec_from_file_location('rhg_blender_composer', COMPOSER_PATH)
comp = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(comp)

ROOM_COLORS = {
    'kitchen': (0.72, 0.78, 0.70, 1.0),
    'dining_room': (0.76, 0.62, 0.42, 1.0),
    'bathroom': (0.72, 0.78, 0.80, 1.0),
    'master_bedroom': (0.72, 0.62, 0.48, 1.0),
    'guest_bedroom': (0.70, 0.64, 0.50, 1.0),
    'living_room': (0.78, 0.66, 0.46, 1.0),
    'balcony': (0.64, 0.72, 0.70, 1.0),
}


def material(name: str, color: tuple[float, float, float, float], roughness: float = 0.65):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.diffuse_color = color
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get('Principled BSDF')
    if bsdf:
        bsdf.inputs['Base Color'].default_value = color
        bsdf.inputs['Roughness'].default_value = roughness
    return mat


def add_cube(name: str, center: tuple[float, float, float], dims: tuple[float, float, float], mat=None):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=center)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = dims
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if mat is not None:
        obj.data.materials.append(mat)
    return obj


def add_floor(room: dict[str, Any], index: int):
    x0, y0, x1, y1 = [float(v) for v in room['bounds_m']]
    mat = material(f"floor_{room['room_type']}", ROOM_COLORS.get(room['room_type'], (0.7, 0.65, 0.55, 1.0)), 0.72)
    obj = add_cube(
        f"floor__{room['room_id']}",
        ((x0 + x1) / 2.0, (y0 + y1) / 2.0, -0.025),
        (max(0.01, x1 - x0), max(0.01, y1 - y0), 0.05),
        mat,
    )
    obj['room_id'] = room['room_id']
    obj['room_type'] = room['room_type']
    return obj


def edge_key(orientation: str, const: float, a: float, b: float):
    lo, hi = sorted((round(float(a), 4), round(float(b), 4)))
    return (orientation, round(float(const), 4), lo, hi)


def room_edges(room: dict[str, Any]):
    x0, y0, x1, y1 = [float(v) for v in room['bounds_m']]
    return [
        edge_key('H', y0, x0, x1),
        edge_key('H', y1, x0, x1),
        edge_key('V', x0, y0, y1),
        edge_key('V', x1, y0, y1),
    ]


def add_wall_segments(key, thickness: float, height: float, wall_mat, *, interior: bool):
    orient, const, a, b = key
    intervals = [(a, b)]
    if interior and (b - a) > 1.45:
        gap_len = 0.85
        middle = (a + b) / 2.0
        gap0 = middle - gap_len / 2.0
        gap1 = middle + gap_len / 2.0
        intervals = [(a, gap0), (gap1, b)]
    for idx, (lo, hi) in enumerate(intervals):
        if hi - lo <= 0.18:
            continue
        if orient == 'H':
            add_cube(
                f"wall__H_{const:.2f}_{lo:.2f}_{hi:.2f}_{idx}",
                ((lo + hi) / 2.0, const, height / 2.0),
                (hi - lo + thickness, thickness, height),
                wall_mat,
            )
        else:
            add_cube(
                f"wall__V_{const:.2f}_{lo:.2f}_{hi:.2f}_{idx}",
                (const, (lo + hi) / 2.0, height / 2.0),
                (thickness, hi - lo + thickness, height),
                wall_mat,
            )


def add_walls(plan: dict[str, Any]):
    wall_mat = material('warm_white_wall_20cm', (0.92, 0.91, 0.86, 1.0), 0.82)
    thickness = float(plan.get('wall_thickness_m', 0.2))
    height = float(plan.get('wall_height_m', 1.35))
    open_pairs = {frozenset(pair) for pair in plan.get('open_room_type_pairs', [])}
    occupants: defaultdict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for room in plan['rooms']:
        for key in room_edges(room):
            occupants[key].append(room)
    for key, rooms in sorted(occupants.items()):
        if len(rooms) >= 2:
            pair = frozenset([rooms[0]['room_type'], rooms[1]['room_type']])
            if pair in open_pairs:
                continue
            add_wall_segments(key, thickness, height, wall_mat, interior=True)
        else:
            add_wall_segments(key, thickness, height, wall_mat, interior=False)


def add_base_outline(plan: dict[str, Any]):
    points = []
    for room in plan['rooms']:
        x0, y0, x1, y1 = [float(v) for v in room['bounds_m']]
        points.extend([(x0, y0), (x1, y1)])
    min_x = min(x for x, _ in points)
    min_y = min(y for _, y in points)
    max_x = max(x for x, _ in points)
    max_y = max(y for _, y in points)
    mat = material('thin_shadow_base', (0.36, 0.36, 0.32, 1.0), 0.9)
    add_cube('scene_base_slab', ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, -0.095), (max_x - min_x + 0.55, max_y - min_y + 0.55, 0.08), mat)
    return min_x, min_y, max_x, max_y


def setup_camera(bounds: tuple[float, float, float, float], scene_id: str):
    min_x, min_y, max_x, max_y = bounds
    center = Vector(((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, 0.45))
    span = max(max_x - min_x, max_y - min_y)
    bpy.ops.object.light_add(type='AREA', location=(center.x - span * 0.25, center.y - span * 0.65, span * 0.9))
    light = bpy.context.object
    light.name = f'{scene_id}__softbox'
    light.data.energy = 650.0
    light.data.size = max(4.0, span * 0.55)
    bpy.ops.object.camera_add(location=(center.x + span * 0.58, center.y - span * 0.86, span * 0.72))
    camera = bpy.context.object
    direction = center - camera.location
    camera.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
    camera.data.lens = 28
    bpy.context.scene.camera = camera
    return camera


def configure_render():
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_EEVEE_NEXT'
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 900
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.view_settings.view_transform = 'Filmic'
    scene.view_settings.look = 'Medium High Contrast'
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    if hasattr(scene, 'eevee'):
        scene.eevee.taa_render_samples = 32


def build_one(manifest_path: Path) -> dict[str, Any]:
    started = time.perf_counter()
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    scene_id = manifest['scene_id']
    scene_dir = manifest_path.parent
    comp._clear()
    configure_render()
    plan = manifest['floor_plan']
    bounds = add_base_outline(plan)
    for index, room in enumerate(plan['rooms']):
        add_floor(room, index)
    add_walls(plan)
    measurements = []
    failures = []
    for item in manifest.get('entities', []):
        t0 = time.perf_counter()
        try:
            measurement = comp._import_entity(item)
            measurement['role'] = item.get('role')
            measurement['room_id'] = item.get('room_id')
            measurement['import_elapsed_s'] = round(time.perf_counter() - t0, 3)
            measurements.append(measurement)
        except Exception as exc:
            failures.append({
                'entity_id': item.get('entity_id'),
                'role': item.get('role'),
                'room_id': item.get('room_id'),
                'asset_id': item.get('asset_id'),
                'canonical_path': item.get('canonical_path'),
                'runtime_path': item.get('runtime_path'),
                'error': f'{type(exc).__name__}: {exc}',
                'elapsed_s': round(time.perf_counter() - t0, 3),
            })
    setup_camera(bounds, scene_id)
    blend_path = scene_dir / f'{scene_id}.blend'
    preview_path = scene_dir / f'{scene_id}_preview.png'
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    render_error = None
    try:
        bpy.context.scene.render.filepath = str(preview_path)
        bpy.ops.render.render(write_still=True)
    except Exception as exc:
        render_error = f'{type(exc).__name__}: {exc}'
    roles_by_room: defaultdict[str, set[str]] = defaultdict(set)
    for item in manifest.get('entities', []):
        roles_by_room[item.get('room_id', '')].add(item.get('role', ''))
    report = {
        'schema': 'robohousegen.fullhome_asset_diversity_test.blender_report.v1',
        'scene_id': scene_id,
        'manifest': str(manifest_path),
        'blend_path': str(blend_path),
        'preview_path': str(preview_path) if render_error is None else None,
        'render_error': render_error,
        'input_entity_count': len(manifest.get('entities', [])),
        'imported_count': len(measurements),
        'failed_count': len(failures),
        'passed': len(failures) == 0 and len(measurements) == len(manifest.get('entities', [])),
        'wall_thickness_m': float(plan.get('wall_thickness_m', 0.2)),
        'wall_height_m': float(plan.get('wall_height_m', 1.35)),
        'room_count': len(plan.get('rooms', [])),
        'roles_by_room': {room: sorted(roles) for room, roles in roles_by_room.items()},
        'measurements': measurements,
        'failures': failures,
        'elapsed_s': round(time.perf_counter() - started, 3),
    }
    report_path = scene_dir / 'blender_report.json'
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
    print(json.dumps({
        'scene_id': scene_id,
        'passed': report['passed'],
        'imported': report['imported_count'],
        'failed': report['failed_count'],
        'elapsed_s': report['elapsed_s'],
        'blend': str(blend_path),
        'preview': str(preview_path) if render_error is None else None,
        'render_error': render_error,
    }, ensure_ascii=False), flush=True)
    return report


def main() -> None:
    args = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    if len(args) != 1:
        raise SystemExit('expected: output_root')
    root = Path(args[0]).resolve()
    started = time.perf_counter()
    manifest_paths = sorted(root.glob('fullhome_asset_v*_*/composition_manifest.runtime.json'))
    if not manifest_paths:
        raise SystemExit(f'no manifests under {root}')
    reports = []
    for manifest_path in manifest_paths:
        reports.append(build_one(manifest_path))
    summary = {
        'schema': 'robohousegen.fullhome_asset_diversity_test.blender_batch_report.v1',
        'output_root': str(root),
        'scene_count': len(reports),
        'passed_count': sum(1 for item in reports if item['passed']),
        'failed_count': sum(1 for item in reports if not item['passed']),
        'total_imported': sum(item['imported_count'] for item in reports),
        'total_failed_imports': sum(item['failed_count'] for item in reports),
        'elapsed_s': round(time.perf_counter() - started, 3),
        'reports': [{
            'scene_id': item['scene_id'],
            'passed': item['passed'],
            'blend_path': item['blend_path'],
            'preview_path': item['preview_path'],
            'imported_count': item['imported_count'],
            'failed_count': item['failed_count'],
            'elapsed_s': item['elapsed_s'],
        } for item in reports],
    }
    (root / 'blender_batch_report.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    if summary['failed_count'] or summary['total_failed_imports']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
