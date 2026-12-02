"""Regression tests for RoboHome-fork upgrades: binary mesh cache, OVRTX DR/WB/baseline, sim USD/MJCF export, and clutter."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

import numpy as np

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from export_sim_usd import (
    build_articulation_hint,
    decompose_furniture_boxes,
    export_sim_package,
    extract_support_surfaces_and_rois,
)
import ovrtx_render
from ovrtx_render import (
    apply_linear_white_balance,
    compute_image_stats,
    load_binary_mesh_archive,
    parse_wb_gains,
    read_part_mesh,
    sample_appearance_randomization,
)
from populate_clutter import inject_clutter_into_mjcf, populate_support_surfaces
import render_case


def _point_in_oriented_box(pt: np.ndarray, box: dict) -> bool:
    c = np.asarray(box['center'], dtype=np.float64)
    hs = np.asarray(box['half_extents'], dtype=np.float64)
    yaw = float(box.get('yaw_rad', 0.0))
    rel = np.asarray(pt, dtype=np.float64) - c
    cos_y, sin_y = math.cos(-yaw), math.sin(-yaw)
    lx = cos_y * rel[0] - sin_y * rel[1]
    ly = sin_y * rel[0] + cos_y * rel[1]
    lz = rel[2]
    return (abs(lx) <= hs[0] + 1e-6) and (abs(ly) <= hs[1] + 1e-6) and (abs(lz) <= hs[2] + 1e-6)


class TestRoboHomeUpgrades(unittest.TestCase):
    def test_binary_mesh_archive_roundtrip_and_invalidation(self):
        with tempfile.TemporaryDirectory() as td:
            exp = Path(td) / 'export'
            cache = Path(td) / 'cache'
            (exp / 'meshes').mkdir(parents=True)
            obj = exp / 'meshes' / 'm0000_0.obj'
            obj.write_text(
                'v 0.0 0.0 0.0\nv 1.0 0.0 0.0\nv 0.0 1.0 0.0\n'
                'vt 0.0 0.0\nvt 1.0 0.0\nvt 0.0 1.0\n'
                'vn 0.0 0.0 1.0\nvn 0.0 0.0 1.0\nvn 0.0 0.0 1.0\n'
                'f 1/1/1 2/2/2 3/3/3\n',
                encoding='utf-8',
            )
            parts = [{'file': 'm0000_0.obj', 'bin_key': 'm0000_0'}]
            arc = load_binary_mesh_archive(exp, parts, auto_build_cache=True, cache_dir=cache)
            self.assertTrue((cache / 'meshes_bin.npz').is_file())
            self.assertFalse((exp / 'meshes_bin.npz').exists(), 'must not mutate export_dir when cache_dir is separate')
            V, VT, VN, F = read_part_mesh(exp, parts[0], bin_archive=arc)
            self.assertEqual(V.shape, (3, 3))
            self.assertEqual(VT.shape, (3, 2))
            self.assertEqual(VN.shape, (3, 3))
            self.assertEqual(F.shape, (1, 3))

            # Update OBJ with newer mtime and verify cache invalidates and reloads updated geometry
            time.sleep(0.02)
            obj.write_text(
                'v 0.0 0.0 0.0\nv 2.5 0.0 0.0\nv 0.0 1.0 0.0\n'
                'f 1 2 3\n',
                encoding='utf-8',
            )
            future_ns = time.time_ns() + 2_000_000_000
            os.utime(obj, ns=(future_ns, future_ns))
            arc2 = load_binary_mesh_archive(exp, parts, auto_build_cache=True, cache_dir=cache)
            V2, _, _, _ = read_part_mesh(exp, {'file': None, 'bin_key': 'm0000_0'}, bin_archive=arc2)
            self.assertAlmostEqual(float(V2[1, 0]), 2.5, places=4)

    def test_appearance_randomization_strictly_disjoint_and_wb_stats(self):
        train_samples = [sample_appearance_randomization(s, split='train') for s in range(300)]
        test_samples = [sample_appearance_randomization(s, split='test') for s in range(300)]

        # Strict disjointness on kelvin, hdri_yaw, iso_scale, rough_delta, light_scale, tints
        for r_tr in train_samples:
            self.assertTrue(-450.0 <= r_tr['kelvin_offset'] <= 450.0)
            self.assertTrue(0.0 <= r_tr['hdri_yaw_deg'] < 180.0)
            self.assertTrue(0.92 <= r_tr['iso_scale'] <= 1.08)
            self.assertTrue(-0.08 <= r_tr['furn_rough_delta'] <= 0.08)
            self.assertTrue(0.90 <= r_tr['light_intensity_scale'] <= 1.10)
            for ch in r_tr['wall_tint'] + r_tr['floor_tint']:
                self.assertTrue(0.94 <= ch <= 1.06)

        for r_te in test_samples:
            self.assertGreaterEqual(abs(r_te['kelvin_offset']), 550.0)
            self.assertTrue(180.0 <= r_te['hdri_yaw_deg'] <= 360.0)
            self.assertFalse(0.90 < r_te['iso_scale'] < 1.10)
            self.assertGreaterEqual(abs(r_te['furn_rough_delta']), 0.10)
            self.assertFalse(0.88 < r_te['light_intensity_scale'] < 1.12)
            for ch in r_te['wall_tint'] + r_te['floor_tint']:
                self.assertFalse(0.92 < ch < 1.08)

        # WB parsing fails fast on invalid input
        self.assertEqual(parse_wb_gains(None), (1.0, 1.0, 1.0))
        self.assertEqual(parse_wb_gains('0.9, 1.0, 1.1'), (0.9, 1.0, 1.1))
        with self.assertRaises(ValueError):
            parse_wb_gains('0.9,1.0')
        with self.assertRaises(ValueError):
            parse_wb_gains('-0.5,1.0,1.0')

        rgb = np.full((8, 8, 3), 128, dtype=np.uint8)
        out = apply_linear_white_balance(rgb, (0.85, 1.0, 1.15))
        self.assertLess(out[0, 0, 0], out[0, 0, 1])
        self.assertGreater(out[0, 0, 2], out[0, 0, 1])
        st_before = compute_image_stats(rgb, camera='c0', converged=True, load_s=0.1)
        st_after = compute_image_stats(out, camera='c0', converged=True, load_s=0.1)
        self.assertNotEqual(st_before['mean_luma'], st_after['mean_luma'])

    def test_table_with_apron_armchair_and_shelf_preserve_clearance(self):
        # 1. Dining table with apron/skirt at z=0.62..0.72 and 4 corner legs
        leg_corners = [(-0.6, -0.4), (0.6, -0.4), (-0.6, 0.4), (0.6, 0.4)]
        legs = []
        for lx, ly in leg_corners:
            for z in np.linspace(0.0, 0.72, 10):
                for dx in (-0.025, 0.025):
                    for dy in (-0.025, 0.025):
                        legs.append([lx + dx, ly + dy, z])
        apron = []
        for x in np.linspace(-0.58, 0.58, 20):
            for y in (-0.36, 0.36):
                for z in (0.63, 0.70):
                    apron.append([x, y, z])
        top = [
            [x, y, z]
            for x in np.linspace(-0.65, 0.65, 8)
            for y in np.linspace(-0.45, 0.45, 8)
            for z in (0.72, 0.76)
        ]
        t_pts = np.asarray(legs + apron + top, dtype=np.float64)
        t_boxes = decompose_furniture_boxes(t_pts, 'dining_table')
        self.assertGreaterEqual(len(t_boxes), 5, 'expected tabletop + 4 corner legs')
        self.assertEqual(t_boxes[0]['part'], 'tabletop')
        # Knee clearance point under table center MUST be completely free of all colliders
        for probe in ([0.0, 0.0, 0.40], [0.2, 0.1, 0.40], [-0.2, -0.1, 0.35]):
            self.assertFalse(
                any(_point_in_oriented_box(np.array(probe), b) for b in t_boxes),
                f'under-table clearance point {probe} was blocked by {t_boxes}',
            )

        # 2. Armchair with armrests at z=0.45..0.64 and rear backrest at y=0.22..0.30, z=0.45..0.95
        seat = [
            [x, y, z]
            for x in np.linspace(-0.30, 0.30, 8)
            for y in np.linspace(-0.30, 0.30, 8)
            for z in (0.0, 0.44)
        ]
        armrests = [
            [x, y, z]
            for x in (-0.30, -0.26, 0.26, 0.30)
            for y in np.linspace(-0.25, 0.28, 8)
            for z in (0.48, 0.62)
        ]
        backrest = [
            [x, y, z]
            for x in np.linspace(-0.30, 0.30, 8)
            for y in (0.24, 0.30)
            for z in np.linspace(0.45, 0.95, 8)
        ]
        c_pts = np.asarray(seat + armrests + backrest, dtype=np.float64)
        c_boxes = decompose_furniture_boxes(c_pts, 'armchair')
        self.assertEqual([b['part'] for b in c_boxes], ['seat_and_base', 'backrest'])
        # Humanoid sitting torso zone above seat pan MUST remain clear
        self.assertFalse(
            any(_point_in_oriented_box(np.array([0.0, -0.10, 0.55]), b) for b in c_boxes),
            f'chair sitting point was blocked by {c_boxes}',
        )

        # 3. Open bookshelf preserves interior cavity
        s_pts = np.asarray([
            [x, y, z]
            for x in (-0.4, 0.4) for y in (-0.18, 0.18) for z in (0.0, 1.2)
        ], dtype=np.float64)
        s_boxes = decompose_furniture_boxes(s_pts, 'bookshelf')
        self.assertFalse(
            any(_point_in_oriented_box(np.array([0.0, 0.0, 0.30]), b) for b in s_boxes),
            f'shelf interior bay was blocked by {s_boxes}',
        )

    def test_support_surfaces_exclude_beds_lamps_and_avoid_existing_obstacles(self):
        # Mesh helper: simple horizontal quad at height z0..z1
        def _box_mesh(lo, hi):
            x0, y0, z0 = lo
            x1, y1, z1 = hi
            v = np.array([
                [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
            ], dtype=np.float64)
            f = np.array([
                [4, 5, 6], [4, 6, 7],  # upward top face
                [0, 2, 1], [0, 3, 2],
            ], dtype=np.int64)
            return v, f

        v_bed, f_bed = _box_mesh([0, 0, 0], [2.0, 1.8, 0.55])
        # Add tall 1.15m headboard vertices
        v_hb = np.array([[0, 0, 0.55], [2.0, 0.08, 1.15], [0, 0.08, 1.15], [2.0, 0, 1.15]], dtype=np.float64)
        v_bed = np.vstack([v_bed, v_hb])

        v_lamp, f_lamp = _box_mesh([3.0, 0.0, 0.55], [3.35, 0.35, 1.15])
        v_ns, f_ns = _box_mesh([2.9, 0.0, 0.0], [3.5, 0.5, 0.55])
        v_cnt, f_cnt = _box_mesh([4.0, 0.0, 0.0], [6.0, 0.8, 0.90])
        v_stove, f_stove = _box_mesh([4.2, 0.1, 0.88], [5.0, 0.7, 0.98])

        entities = [
            {'entity_id': 'master_bed', 'category': 'bed', 'room_id': 'master', 'is_arch': False, 'lo': [0, 0, 0], 'hi': [2.0, 1.8, 1.15]},
            {'entity_id': 'bedroom_3_lamp', 'category': 'table_lamp', 'room_id': 'bedroom_3', 'is_arch': False, 'lo': [3.0, 0.0, 0.55], 'hi': [3.35, 0.35, 1.15]},
            {'entity_id': 'bedside_table_1', 'category': 'bedside_table', 'room_id': 'master', 'is_arch': False, 'lo': [2.9, 0.0, 0.0], 'hi': [3.5, 0.5, 0.55]},
            {'entity_id': 'kitchen_counter', 'category': 'kitchen_counter', 'room_id': 'kitchen', 'is_arch': False, 'lo': [4.0, 0.0, 0.0], 'hi': [6.0, 0.8, 0.90]},
            {'entity_id': 'stove', 'category': 'stove', 'room_id': 'kitchen', 'is_arch': False, 'lo': [4.2, 0.1, 0.88], 'hi': [5.0, 0.7, 0.98]},
        ]
        geom = {
            'master_bed': (v_bed, f_bed),
            'bedroom_3_lamp': (v_lamp, f_lamp),
            'bedside_table_1': (v_ns, f_ns),
            'kitchen_counter': (v_cnt, f_cnt),
            'stove': (v_stove, f_stove),
        }
        surfaces, rois = extract_support_surfaces_and_rois(entities, entity_geometry=geom)
        surf_ids = {s['entity_id'] for s in surfaces}
        self.assertNotIn('master_bed', surf_ids)
        self.assertNotIn('bedroom_3_lamp', surf_ids)
        self.assertNotIn('stove', surf_ids)
        self.assertIn('kitchen_counter', surf_ids)
        self.assertIn('bedside_table_1', surf_ids)

        # Bedside table must NOT be misclassified as cloth_bedding ROI
        bed_rois = [r for r in rois if r['multiphysics_kind'] == 'cloth_bedding']
        self.assertEqual([r['entity_id'] for r in bed_rois], ['master_bed'])
        self.assertLess(bed_rois[0]['bounds_min'][2], 0.60, 'bed ROI must track mattress height, not headboard')

        # Clutter on kitchen_counter must never overlap the stove
        placements = populate_support_surfaces(surfaces, scene_entities=entities, seed=42, max_per_surface=5)
        cnt_items = [p for p in placements if p['surface_entity_id'] == 'kitchen_counter']
        self.assertGreaterEqual(len(cnt_items), 1)
        for item in cnt_items:
            px, py, _ = item['pos_m']
            r = item['radius_m']
            overlaps_stove = (px + r > 4.2 and px - r < 5.0 and py + r > 0.1 and py - r < 0.7)
            self.assertFalse(overlaps_stove, f'clutter {item} overlaps stove')

    def test_sim_export_has_floor_walls_real_hinged_door_and_dynamic_clutter(self):
        with tempfile.TemporaryDirectory() as td:
            exp = Path(td) / 'export'
            out = Path(td) / 'sim'
            exp.mkdir(parents=True)

            def _cube_vf(lo, hi):
                x0, y0, z0 = lo
                x1, y1, z1 = hi
                v = np.array([
                    [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                    [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
                ], dtype=np.float32)
                f = np.array([
                    [4, 5, 6], [4, 6, 7], [0, 2, 1], [0, 3, 2],
                    [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
                    [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7],
                ], dtype=np.int32)
                return v, f

            vf = {
                'fl': _cube_vf([-2, -2, -0.05], [5, 5, 0.0]),
                'wl': _cube_vf([-2, -2, 0.0], [5, -1.9, 2.8]),
                'df': _cube_vf([0.0, 2.0, 0.0], [0.06, 2.06, 2.3]),
                'dl': _cube_vf([0.06, 2.0, 0.01], [0.92, 2.045, 2.30]),
                'dp': _cube_vf([0.055, 2.02, 0.3], [0.065, 2.03, 2.0]),
                'dh': _cube_vf([0.82, 2.05, 0.98], [0.88, 2.08, 1.03]),
                'tb': _cube_vf([1.0, 0.0, 0.0], [2.4, 0.9, 0.75]),
                'fr': _cube_vf([3.5, 0.0, 0.0], [4.2, 0.7, 1.8]),
            }
            npz_dict = {}
            for k, (v, f) in vf.items():
                npz_dict[f'{k}__v'] = v
                npz_dict[f'{k}__f'] = f
            np.savez(exp / 'meshes_bin.npz', **npz_dict)

            def _part(key, obj, ent, cols):
                v = vf[key][0]
                return {
                    'entity': ent, 'object': obj, 'file': None, 'bin_key': key,
                    'collections': cols, 'material': {},
                    'lo': v.min(0).tolist(), 'hi': v.max(0).tolist(),
                }

            (exp / 'export.json').write_text(json.dumps({
                'mesh_format': 'npz',
                'parts': [
                    _part('fl', 'floor__whole_house', None, ['01_Floors']),
                    _part('wl', 'wall__exterior__0', None, ['02_Walls_Lower']),
                    _part('df', 'door_frame__door__a__b__hinge_jamb', None, ['Scene Collection']),
                    _part('dl', 'door_leaf__door__a__b', None, ['05_Doors']),
                    _part('dp', 'door_hinge_pin__door__a__b', None, ['05_Doors']),
                    _part('dh', 'door_handle__door__a__b', None, ['05_Doors']),
                    _part('tb', 'entity__dining_table', 'dining_table', ['Collection']),
                    _part('fr', 'entity__refrigerator', 'refrigerator', ['Collection']),
                ],
            }), encoding='utf-8')
            manifest = Path(td) / 'manifest.json'
            manifest.write_text(json.dumps({
                'floor_plan': {'rooms': [{'room_id': 'dining', 'room_type': 'dining_room', 'bounds_m': [-2, -2, 5, 5]}]},
                'entities': [
                    {'entity_id': 'dining_table', 'category': 'dining_table', 'room_id': 'dining'},
                    {'entity_id': 'refrigerator', 'category': 'refrigerator', 'room_id': 'dining'},
                ],
            }), encoding='utf-8')

            # If pxr is absent, requesting write_usd=True must fail fast (never silently null)
            has_pxr = True
            try:
                import pxr  # noqa: F401
            except ImportError:
                has_pxr = False

            if not has_pxr:
                with self.assertRaises(RuntimeError):
                    export_sim_package(exp, out, manifest_path=manifest, write_usd=True, write_mjcf=False)

            sim = export_sim_package(
                exp, out, manifest_path=manifest,
                write_usd=has_pxr, write_mjcf=True,
                with_clutter=True, clutter_seed=42, clutter_max_per_surface=3,
            )
            self.assertEqual(sim['n_floor_colliders'], 1)
            self.assertEqual(sim['n_wall_colliders'], 1)
            # Only the 1 real door_leaf is counted as an articulation; fridge is a static hint; door_frame is static
            self.assertEqual(sim['n_articulations'], 1)
            self.assertEqual(sim['n_articulation_hints'], 1)
            self.assertGreaterEqual(sim['n_clutter_objects'], 1)

            # Parse MJCF and verify floor, wall, real hinge joint body, and freejoint clutter bodies exist
            tree = ET.parse(out / 'home_sim.xml')
            wb = tree.getroot().find('worldbody')
            self.assertIsNotNone(wb)
            geom_names = [g.attrib['name'] for g in wb.findall('geom')]
            self.assertTrue(any('arch_floor' in n for n in geom_names))
            self.assertTrue(any('arch_wall' in n for n in geom_names))
            hinge_joints = [j for j in wb.findall('.//joint') if j.attrib.get('type') == 'hinge']
            self.assertEqual(len(hinge_joints), 1)
            free_joints = wb.findall('.//freejoint')
            self.assertEqual(len(free_joints), sim['n_clutter_objects'])

            # If pxr is installed, verify USD stage passes RoboHome's native articulation validator with 0 issues
            if has_pxr:
                art_mod_dir = Path(__file__).resolve().parents[1] / 'src/engine/source/packages/asset_registry'
                if str(art_mod_dir) not in sys.path:
                    sys.path.insert(0, str(art_mod_dir))
                import articulation as native_art
                rep = native_art.inspect_native(out / 'scene_physics.usdc')
                self.assertEqual(rep['movable_joint_count'], 1)
                self.assertEqual(rep['issues'], [])
                self.assertEqual(rep['status'], 'native_ready_for_physics')

    def test_render_case_forwards_binary_only_and_ovrtx_options(self):
        exp_cmd = render_case._export_pbr_command('blender-bin', Path('a.blend'), Path('/tmp/exp'))
        self.assertIn('--binary-only', exp_cmd)
        self.assertEqual(exp_cmd[-1], str(Path('/tmp/exp')))

        ov_cmd = render_case._ovrtx_command(
            'ovrtx-py', Path('/tmp/exp'), Path('/tmp/m.json'), Path('/tmp/out'),
            samples=32, width=640, height=360, ovrtx_gpu='1', ovrtx_mode='PathTracing',
            ovrtx_preset='opt_pbr_bright', ovrtx_randomize_seed=7,
            ovrtx_randomize_split='test', ovrtx_wb_gains='0.96,1.0,1.04',
        )
        self.assertIn('--preset', ov_cmd)
        self.assertEqual(ov_cmd[ov_cmd.index('--preset') + 1], 'opt_pbr_bright')
        self.assertIn('--randomize-seed', ov_cmd)
        self.assertIn('--randomize-split', ov_cmd)
        self.assertIn('--wb-gains', ov_cmd)

    def test_ensure_png_invalidates_stale_cache_on_npy_update(self):
        with tempfile.TemporaryDirectory() as td:
            tex_dir = Path(td) / 'textures'
            png_cache = Path(td) / '_png_textures'
            tex_dir.mkdir()
            npy = tex_dir / 't000.npy'
            np.save(npy, np.full((4, 4, 3), 50, dtype=np.uint8))
            p1 = ovrtx_render._ensure_png(tex_dir, png_cache, 't000.png')
            self.assertIsNotNone(p1)
            from PIL import Image
            self.assertEqual(int(np.asarray(Image.open(p1))[0, 0, 0]), 50)

            # Overwrite source npy with newer mtime and verify cached PNG refreshes atomically
            np.save(npy, np.full((4, 4, 3), 200, dtype=np.uint8))
            future_ns = time.time_ns() + 2_000_000_000
            os.utime(npy, ns=(future_ns, future_ns))
            p2 = ovrtx_render._ensure_png(tex_dir, png_cache, 't000.png')
            self.assertIsNotNone(p2)
            self.assertEqual(int(np.asarray(Image.open(p2))[0, 0, 0]), 200)


if __name__ == '__main__':
    unittest.main()
