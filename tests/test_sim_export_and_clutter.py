"""Unit tests for RoboHome fork upgrades: binary mesh cache, OVRTX randomization, sim export, clutter, and fast collision."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from export_sim_usd import build_articulation_spec, decompose_furniture_boxes, export_sim_package, extract_support_surfaces_and_rois
from fast_collision import LocalGeometryCache, batch_aabb_overlaps, batch_obb2d_sat_overlaps
from ovrtx_render import apply_linear_white_balance, load_binary_mesh_archive, read_part_mesh, sample_appearance_randomization
from populate_clutter import populate_support_surfaces


class TestRoboHomeUpgrades(unittest.TestCase):
    def test_binary_mesh_archive_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            exp = Path(td)
            (exp / 'meshes').mkdir()
            obj = exp / 'meshes' / 'm0000_0.obj'
            obj.write_text(
                'v 0.0 0.0 0.0\nv 1.0 0.0 0.0\nv 0.0 1.0 0.0\n'
                'vt 0.0 0.0\nvt 1.0 0.0\nvt 0.0 1.0\n'
                'vn 0.0 0.0 1.0\nvn 0.0 0.0 1.0\nvn 0.0 0.0 1.0\n'
                'f 1/1/1 2/2/2 3/3/3\n',
                encoding='utf-8',
            )
            parts = [{'file': 'm0000_0.obj', 'bin_key': 'm0000_0'}]
            arc = load_binary_mesh_archive(exp, parts, auto_build_cache=True)
            self.assertTrue((exp / 'meshes_bin.npz').is_file())
            V, VT, VN, F = read_part_mesh(exp, parts[0], bin_archive=arc)
            self.assertEqual(V.shape, (3, 3))
            self.assertEqual(VT.shape, (3, 2))
            self.assertEqual(VN.shape, (3, 3))
            self.assertEqual(F.shape, (1, 3))

    def test_appearance_randomization_disjoint_splits(self):
        r_train = sample_appearance_randomization(7, split='train')
        r_test = sample_appearance_randomization(7, split='test')
        self.assertTrue(r_train['enabled'] and r_test['enabled'])
        self.assertLess(r_train['hdri_yaw_deg'], 180.0)
        self.assertGreaterEqual(r_test['hdri_yaw_deg'], 180.0)
        rgb = np.full((4, 4, 3), 128, dtype=np.uint8)
        out = apply_linear_white_balance(rgb, (0.9, 1.0, 1.1))
        self.assertLess(out[0, 0, 0], out[0, 0, 1])
        self.assertGreater(out[0, 0, 2], out[0, 0, 1])

    def test_table_and_chair_decomposition_preserves_clearance(self):
        # Table: 4 corner legs + top slab
        legs = np.array([
            [-0.6, -0.4, 0.0], [-0.55, -0.35, 0.70],
            [0.55, -0.4, 0.0], [0.6, -0.35, 0.70],
            [-0.6, 0.35, 0.0], [-0.55, 0.4, 0.70],
            [0.55, 0.35, 0.0], [0.6, 0.4, 0.70],
        ], dtype=np.float64)
        # Repeat legs to exceed min-points threshold per quadrant
        legs_dense = np.repeat(legs, 4, axis=0)
        top = np.array([
            [-0.6, -0.4, 0.72], [0.6, -0.4, 0.72], [-0.6, 0.4, 0.78], [0.6, 0.4, 0.78],
        ], dtype=np.float64)
        boxes = decompose_furniture_boxes(np.vstack([legs_dense, top]), 'dining_table')
        self.assertGreaterEqual(len(boxes), 2)
        self.assertEqual(boxes[0]['part'], 'tabletop')
        self.assertGreater(boxes[0]['lo'][2], 0.65)

        chair_pts = np.vstack([
            np.array([[-0.2, -0.2, 0.0], [0.2, 0.2, 0.45]] * 4),
            np.array([[-0.2, 0.15, 0.50], [0.2, 0.2, 0.90]] * 4),
        ])
        cboxes = decompose_furniture_boxes(chair_pts, 'dining_chair')
        self.assertEqual([b['part'] for b in cboxes], ['seat_and_base', 'backrest'])

    def test_sim_export_and_clutter_populator(self):
        with tempfile.TemporaryDirectory() as td:
            exp = Path(td) / 'export'
            out = Path(td) / 'sim'
            (exp / 'meshes').mkdir(parents=True)
            # Dining table + fridge
            verts_t = np.array([
                [-0.6, -0.4, 0.0], [0.6, 0.4, 0.0], [-0.6, -0.4, 0.75], [0.6, 0.4, 0.75],
            ], dtype=np.float32)
            verts_f = np.array([
                [2.0, 0.0, 0.0], [2.7, 0.7, 0.0], [2.0, 0.0, 1.8], [2.7, 0.7, 1.8],
            ], dtype=np.float32)
            faces = np.array([[0, 1, 2], [1, 2, 3]], dtype=np.int32)
            np.savez(exp / 'meshes_bin.npz', t0__v=verts_t, t0__f=faces, f0__v=verts_f, f0__f=faces)
            (exp / 'export.json').write_text(json.dumps({
                'parts': [
                    {'entity': 'table_1', 'object': 'dining_table', 'file': 't0.obj', 'bin_key': 't0', 'collections': ['04_Furniture'], 'material': {}},
                    {'entity': 'fridge_1', 'object': 'refrigerator', 'file': 'f0.obj', 'bin_key': 'f0', 'collections': ['04_Furniture'], 'material': {}},
                ],
            }), encoding='utf-8')
            manifest = Path(td) / 'manifest.json'
            manifest.write_text(json.dumps({
                'floor_plan': {'rooms': [{'room_id': 'dining', 'room_type': 'dining_room', 'bounds_m': [-2, -2, 4, 4]}]},
                'entities': [
                    {'entity_id': 'table_1', 'category': 'dining_table', 'room_id': 'dining'},
                    {'entity_id': 'fridge_1', 'category': 'refrigerator', 'room_id': 'dining'},
                ],
            }), encoding='utf-8')
            sim = export_sim_package(exp, out, manifest_path=manifest, write_usd=False, write_mjcf=True)
            self.assertEqual(sim['n_articulations'], 1)
            self.assertEqual(sim['n_support_surfaces'], 1)
            self.assertEqual(sim['n_multiphysics_rois'], 1)
            self.assertTrue((out / 'home_sim.xml').is_file())
            clutter = populate_support_surfaces(sim['support_surfaces'], seed=42, max_per_surface=4)
            self.assertGreaterEqual(len(clutter), 1)
            for item in clutter:
                self.assertGreater(item['pos_m'][2], 0.75)

    def test_fast_collision_and_cache(self):
        c_lo = np.array([[0.0, 0.0, 0.0], [5.0, 5.0, 0.0]])
        c_hi = np.array([[1.0, 1.0, 1.0], [6.0, 6.0, 1.0]])
        o_lo = np.array([[0.5, 0.5, 0.0]])
        o_hi = np.array([[1.5, 1.5, 1.0]])
        ov = batch_aabb_overlaps(c_lo, c_hi, o_lo, o_hi)
        self.assertEqual(ov.tolist(), [[True], [False]])

        sat = batch_obb2d_sat_overlaps(
            np.array([[0.0, 0.0], [3.0, 0.0]]),
            np.array([[0.5, 0.5], [0.5, 0.5]]),
            np.array([0.0, 0.4]),
            np.array([[0.8, 0.0]]),
            np.array([[0.5, 0.5]]),
            np.array([0.0]),
        )
        self.assertEqual(sat.tolist(), [[True], [False]])

        with tempfile.TemporaryDirectory() as td:
            c = LocalGeometryCache(Path(td) / 'cache')
            sample = Path(td) / 'a.txt'
            sample.write_text('hello', encoding='utf-8')
            self.assertIsNone(c.get(sample))
            c.put(sample, {'bounds': [0, 1]})
            self.assertEqual(c.get(sample), {'bounds': [0, 1]})


if __name__ == '__main__':
    unittest.main()
