"""Unit tests for procedural curtains, ajar door reposing, MuJoCo <flexcomp> export, and multiphysics CLI."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import numpy as np

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import multiphysics_sim as mps
import ovrtx_render as ovr
import populate_clutter as pc
import procedural_assets as pa
import render_case


class TestCurtainsDoorsAndMultiphysics(unittest.TestCase):
    def test_procedural_curtain_pair_builds_pleated_panels_and_rod(self):
        curt = pa.build_procedural_curtain_pair(window_width_m=1.8, curtain_height_m=2.3, seed=5)
        self.assertEqual(curt.category, 'curtain')
        self.assertTrue(curt.deformable)
        names = {sm.name for sm in curt.submeshes}
        self.assertEqual(names, {'rod_hardware', 'drape_left', 'drape_right', 'sheer_left', 'sheer_right'})
        lo, hi = curt.bounds
        self.assertAlmostEqual(float(lo[2]), 0.0, places=3)
        self.assertGreater(float(hi[2]), 2.30)
        # Verify sinusoidal pleats create >3 cm depth modulation in +Y
        dl = next(sm for sm in curt.submeshes if sm.name == 'drape_left')
        self.assertGreater(float(dl.vertices[:, 1].max() - dl.vertices[:, 1].min()), 0.03)
        self.assertGreaterEqual(len(curt.textures), 3)

    def test_door_repose_rotates_leaf_from_90deg_open_to_ajar_angle(self):
        # Hinge at (5.0, 6.0), doorway runs along +Y (V wall at x=5.0, interval [6.0, 7.0]),
        # leaf baked at 90 deg open pointing along +X: center at (5.5, 6.0)
        v0 = np.array([[5.0, 6.0, 0.0], [6.0, 6.0, 0.0]], dtype=np.float32)
        n0 = np.array([[0.0, 1.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
        # Rotate +55 deg (from 90 deg open to 35 deg ajar toward +Y)
        rot_rad = math.radians(55.0)
        v1, n1 = ovr._rotate_xy_about(v0, n0, 5.0, 6.0, rot_rad)
        # Hinge vertex stays fixed
        self.assertTrue(np.allclose(v1[0], [5.0, 6.0, 0.0], atol=1e-5))
        # Tip at (6, 6) rotates to (5 + cos(55°), 6 + sin(55°))
        self.assertAlmostEqual(float(v1[1, 0]), 5.0 + math.cos(rot_rad), places=4)
        self.assertAlmostEqual(float(v1[1, 1]), 6.0 + math.sin(rot_rad), places=4)
        self.assertAlmostEqual(float(np.linalg.norm(n1[0])), 1.0, places=5)

    def test_mjcf_deformable_cloth_flexcomp_injection(self):
        with tempfile.TemporaryDirectory() as td:
            mjcf = Path(td) / 'test.xml'
            mjcf.write_text('<mujoco><worldbody/></mujoco>\n', encoding='utf-8')
            placements = [
                {
                    'object_id': 'clutter_00_00_napkin',
                    'category': 'napkin',
                    'shape': 'box',
                    'pos_m': [1.0, 2.0, 0.76],
                    'z_base_m': 0.75,
                    'yaw_rad': 0.2,
                    'radius_m': 0.128,
                    'height_m': 0.013,
                    'mass_kg': 0.06,
                    'friction': 0.92,
                    'rgba': [0.9, 0.86, 0.78, 1.0],
                    'deformable': True,
                },
                {
                    'object_id': 'clutter_00_01_mug',
                    'category': 'mug',
                    'shape': 'cylinder',
                    'pos_m': [1.4, 2.0, 0.80],
                    'z_base_m': 0.75,
                    'yaw_rad': 0.0,
                    'radius_m': 0.075,
                    'height_m': 0.097,
                    'mass_kg': 0.28,
                    'friction': 0.75,
                    'rgba': [0.85, 0.85, 0.88, 1.0],
                    'deformable': False,
                },
            ]
            n = pc.inject_clutter_into_mjcf(mjcf, placements, deformable_cloth=True)
            self.assertEqual(n, 2)
            root = ET.parse(mjcf).getroot()
            wb = root.find('worldbody')
            flexes = [c for c in wb if c.tag == 'flexcomp']
            bodies = [c for c in wb if c.tag == 'body']
            self.assertEqual(len(flexes), 1)
            self.assertEqual(flexes[0].attrib['dim'], '2')
            self.assertEqual(len(bodies), 1)

    def test_render_case_forwards_curtain_and_door_flags(self):
        cmd = render_case._ovrtx_command(
            'ovrtx-py', Path('/tmp/e'), Path('/tmp/m.json'), Path('/tmp/o'),
            samples=32, width=640, height=360, ovrtx_gpu='0', ovrtx_mode='PathTracing',
            ovrtx_auto_curtains=True, ovrtx_door_open_deg=35.0, ovrtx_door_frames=True,
        )
        self.assertIn('--auto-curtains', cmd)
        self.assertIn('--door-open-deg', cmd)
        self.assertEqual(cmd[cmd.index('--door-open-deg') + 1], '35.0')
        self.assertIn('--door-frames', cmd)

    def test_multiphysics_surface_picker_and_obj_writer(self):
        sim_man = {
            'support_surfaces': [
                {'entity_id': 'coffee_table_01', 'category': 'coffee_table', 'room_id': 'living', 'bounds_xy_m': [0, 0, 1, 1], 'z_top_m': 0.45},
                {'entity_id': 'kitchen_counter_01', 'category': 'kitchen_counter', 'room_id': 'kitchen', 'bounds_xy_m': [4, 1, 6, 2], 'z_top_m': 0.90},
            ]
        }
        picked = mps._pick_surface(sim_man, ('kitchen', 'dining'))
        self.assertEqual(picked['entity_id'], 'kitchen_counter_01')
        cx, cy, z = mps._surface_center_and_z(picked)
        self.assertAlmostEqual(cx, 5.0)
        self.assertAlmostEqual(cy, 1.5)
        self.assertAlmostEqual(z, 0.90)


if __name__ == '__main__':
    unittest.main()
