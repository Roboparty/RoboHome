"""Unit tests for procedural household assets, custom MDL shaders, visual dresser, and OVRTX integration."""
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

import procedural_assets as pa
import render_case
import visual_assets as va


class TestProceduralAssetsAndVisualPipeline(unittest.TestCase):
    def test_all_categories_build_cleanly_sit_flush_and_have_outward_normals(self):
        revolved_cats = {'mug', 'cup', 'wine_glass', 'bottle', 'wine_bottle', 'bowl', 'plate', 'apple', 'pen_holder'}
        for idx, cat in enumerate(pa.SUPPORTED_CATEGORIES):
            asset = pa.build_procedural_asset(cat, seed=idx)
            self.assertGreaterEqual(len(asset.submeshes), 1, cat)
            lo, hi = asset.bounds
            self.assertGreater(hi[2] - lo[2], 0.005, f'{cat} height too small')
            self.assertLess(abs(lo[2]), 0.0025, f'{cat} does not sit flush on z=0 (z_min={lo[2]})')

            for sm in asset.submeshes:
                self.assertGreater(len(sm.vertices), 3, f'{cat}/{sm.name}')
                self.assertGreater(len(sm.faces), 1, f'{cat}/{sm.name}')
                self.assertEqual(sm.normals.shape, sm.vertices.shape)
                self.assertEqual(sm.uvs.shape, (len(sm.vertices), 2))
                self.assertTrue(np.all(np.isfinite(sm.vertices)))
                self.assertTrue(np.all(np.isfinite(sm.normals)))
                norms_len = np.linalg.norm(sm.normals, axis=1)
                self.assertTrue(np.all(norms_len > 0.5), f'degenerate normals in {cat}/{sm.name}')
                self.assertLess(int(sm.faces.max()), len(sm.vertices))
                self.assertGreaterEqual(int(sm.faces.min()), 0)

            # Verify outward CCW winding (positive signed volume) on ALL closed revolved submeshes
            if cat in revolved_cats:
                for sm in asset.submeshes:
                    if sm.name in ('paper_label', 'tissue'):
                        continue
                    vol = pa.signed_mesh_volume(sm.vertices, sm.faces)
                    self.assertGreater(vol, 0.0, f'{cat}/{sm.name} has inverted normals (signed_vol={vol})')

        # Verify wine_bottle preserves its own category and unknown categories raise unless fallback_to_mug=True
        self.assertEqual(pa.build_procedural_asset('wine_bottle', seed=1).category, 'wine_bottle')
        with self.assertRaises(ValueError):
            pa.build_procedural_asset('nonexistent_widget', seed=0)

        # Verify wine_glass liquid sits strictly inside the glass inner wall (no interpenetration or 7mm gap)
        for seed in range(20):
            wg = pa.build_procedural_asset('wine_glass', seed=seed)
            liq = next((sm for sm in wg.submeshes if sm.name == 'liquid'), None)
            if liq is not None:
                pts = liq.vertices
                rs = np.hypot(pts[:, 0], pts[:, 1])
                zs = pts[:, 2]
                # Inner bowl wall piecewise linear: (0.009,0.102)->(0.031,0.126)->(0.036,0.155)
                wall_r = np.where(
                    zs <= 0.126,
                    0.009 + (0.031 - 0.009) * np.clip((zs - 0.102) / (0.126 - 0.102), 0.0, 1.0),
                    0.031 + (0.036 - 0.031) * np.clip((zs - 0.126) / (0.155 - 0.126), 0.0, 1.0),
                )
                self.assertTrue(np.all(rs <= wall_r + 1e-4), 'wine_glass liquid penetrates glass wall')
                break

    def test_custom_mdl_files_exist_and_procedural_textures_are_valid(self):
        for fname in ('RoboHomeDielectric.mdl', 'RoboHomeFabric.mdl', 'RoboHomeCeramic.mdl'):
            p = pa.MDL_DIR / fname
            self.assertTrue(p.is_file(), f'missing custom MDL shader {p}')
            txt = p.read_text(encoding='utf-8')
            self.assertIn('mdl 1.7;', txt)

        alb, nor, rgh = pa.generate_woven_fabric_maps(size=128, seed=3)
        self.assertEqual(alb.shape, (128, 128, 3))
        self.assertEqual(nor.shape, (128, 128, 3))
        self.assertEqual(rgh.shape, (128, 128, 3))
        # Tangent-space normal map Z channel must dominate (~200-255)
        self.assertGreater(float(nor[..., 2].mean()), 200.0)

        lbl = pa.generate_bottle_label_texture(seed=5)
        self.assertEqual(lbl.shape, (256, 512, 3))
        cov = pa.generate_book_cover_texture(seed=5)
        self.assertEqual(cov.shape, (384, 384, 3))

    def test_standalone_asset_export_obj_and_optional_usd(self):
        has_pxr = True
        try:
            import pxr  # noqa: F401
        except ImportError:
            has_pxr = False

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'bottle_asset'
            meta = pa.export_standalone_asset('bottle', out, seed=2, write_usd=has_pxr, write_obj=True)
            self.assertEqual(meta['category'], 'bottle')
            self.assertTrue((out / 'bottle.obj').is_file())
            self.assertTrue((out / 'bottle_meta.json').is_file())
            self.assertGreaterEqual(len(meta['textures']), 1)
            if has_pxr:
                self.assertTrue((out / 'bottle.usdc').is_file())
                self.assertTrue((out / 'mdl' / 'RoboHomeDielectric.mdl').is_file())

    def test_visual_assets_offline_fallback_and_render_case_cli_forwarding(self):
        with tempfile.TemporaryDirectory() as td:
            # Offline cache miss returns None gracefully without raising
            self.assertIsNone(va.fetch_hdri('warm_interior_day', cache_dir=Path(td), allow_download=False))
            self.assertIsNone(va.fetch_pbr_texture_set('terry_cloth', cache_dir=Path(td), allow_download=False))

        cmd = render_case._ovrtx_command(
            'ovrtx-py', Path('/tmp/exp'), Path('/tmp/m.json'), Path('/tmp/out'),
            samples=32, width=640, height=360, ovrtx_gpu='0', ovrtx_mode='PathTracing',
            ovrtx_preset='opt_pbr_cinematic', ovrtx_auto_clutter=True, ovrtx_practical_lamps=True,
        )
        self.assertIn('--preset', cmd)
        self.assertEqual(cmd[cmd.index('--preset') + 1], 'opt_pbr_cinematic')
        self.assertIn('--auto-clutter', cmd)
        self.assertIn('--practical-lamps', cmd)

    def test_flat_normal_sanitization_exposed_deck_z_and_clutter_diversity(self):
        import export_sim_usd as esu
        import ovrtx_render as ovr
        import populate_clutter as pc

        # 1. Bevel-bleed tilted normals on a 1.5m x 0.6m flat countertop must snap to exact +Z faceVarying
        V = np.array([
            [0.0, 0.0, 0.8982],
            [1.5, 0.0, 0.8982],
            [1.5, 0.6, 0.8982],
            [0.0, 0.6, 0.8982],
        ], dtype=np.float32)
        F = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
        VN_tilted = np.array([
            [0.0, -0.071, 0.997],
            [0.0, -0.071, 0.997],
            [0.0, 0.071, 0.997],
            [0.0, 0.071, 0.997],
        ], dtype=np.float32)
        clean_n, interp = ovr._sanitize_flat_face_normals(V, VN_tilted, F)
        self.assertEqual(interp, 'faceVarying')
        self.assertEqual(clean_n.shape, (6, 3))
        self.assertTrue(np.allclose(clean_n, [0.0, 0.0, 1.0], atol=1e-5))

        # 2. _upward_deck_z must select exposed top slab (0.8982) instead of averaging with sub-slab (0.8798)
        V_two = np.vstack([V, V - np.array([0.0, 0.0, 0.0184], dtype=np.float32)])
        F_two = np.vstack([F, F + 4])
        dz, _, _ = esu._upward_deck_z(V_two, F_two, 0.70, 0.95)
        self.assertIsNotNone(dz)
        self.assertAlmostEqual(float(dz), 0.8982, places=3)

        # 2b. Desk with hutch (1.0 m^2 desk at 0.75m + 0.5 m^2 shelf at 1.00m) must keep 0.75m primary desktop
        V_desk = np.array([
            [0.0, 0.0, 0.75], [1.0, 0.0, 0.75], [1.0, 1.0, 0.75], [0.0, 1.0, 0.75],
            [0.0, 0.0, 1.00], [1.0, 0.0, 1.00], [1.0, 0.5, 1.00], [0.0, 0.5, 1.00],
        ], dtype=np.float32)
        F_desk = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int32)
        dz_desk, _, _ = esu._upward_deck_z(V_desk, F_desk, 0.45, 1.15)
        self.assertIsNotNone(dz_desk)
        self.assertAlmostEqual(float(dz_desk), 0.75, places=2)

        # 2c. Smooth 12-sided vertical cylinder must NOT be flattened by _sanitize_flat_face_normals
        th = np.linspace(0.0, 2.0 * np.pi, 13)[:-1]
        r_cyl, h_cyl = 0.4, 0.9
        vc_bot = np.column_stack([r_cyl * np.cos(th), r_cyl * np.sin(th), np.zeros_like(th)])
        vc_top = np.column_stack([r_cyl * np.cos(th), r_cyl * np.sin(th), np.full_like(th, h_cyl)])
        V_cyl = np.vstack([vc_bot, vc_top]).astype(np.float32)
        VN_cyl = np.vstack([
            np.column_stack([np.cos(th), np.sin(th), np.zeros_like(th)]),
            np.column_stack([np.cos(th), np.sin(th), np.zeros_like(th)]),
        ]).astype(np.float32)
        F_cyl = np.array([
            tri for i in range(12)
            for tri in ([i, (i + 1) % 12, 12 + (i + 1) % 12], [i, 12 + (i + 1) % 12, 12 + i])
        ], dtype=np.int32)
        _, cyl_interp = ovr._sanitize_flat_face_normals(V_cyl, VN_cyl, F_cyl)
        self.assertEqual(cyl_interp, 'vertex')

        # 3. Single surface clutter draws distinct categories without replacement first & matches mesh bounds
        surf = [{
            'entity_id': 'coffee_table_01',
            'category': 'coffee_table',
            'room_id': 'living_room',
            'bounds_xy_m': [0.0, 0.0, 1.4, 0.9],
            'z_top_m': 0.45,
        }]
        placed = pc.populate_support_surfaces(surf, seed=7, max_per_surface=4)
        cats = [p['category'] for p in placed]
        self.assertEqual(len(cats), len(set(cats)), f'duplicate clutter categories on single surface: {cats}')

        for sname, entries in pc.CATALOG_BY_SURFACE.items():
            for spec in entries:
                a = pa.build_procedural_asset(spec['category'], seed=0)
                lo, hi = a.bounds
                all_v = np.vstack([sm.vertices for sm in a.submeshes])
                true_r = float(np.max(np.hypot(all_v[:, 0], all_v[:, 1])))
                true_h = float(hi[2] - lo[2])
                self.assertGreaterEqual(spec['radius_m'] + 1e-4, true_r, f'{sname}/{spec["category"]} radius too small')
                self.assertGreaterEqual(spec['height_m'] + 1e-4, true_h, f'{sname}/{spec["category"]} height too small')
                self.assertAlmostEqual(spec['mass_kg'], a.mass_kg, places=3)
                self.assertAlmostEqual(spec['friction'], a.friction, places=3)

        # 4. PBR channel classification must not confuse 'nordic_wood_rough_2k.jpg' with normal maps
        self.assertEqual(va._classify_pbr_channel('nordic_wood_rough_2k.jpg'), 'roughness')
        self.assertEqual(va._classify_pbr_channel('manor_stone_metal_2k.jpg'), 'metallic')
        self.assertEqual(va._classify_pbr_channel('terry_cloth_nor_gl_2k.jpg'), 'normal')
        self.assertEqual(va._classify_pbr_channel('terry_cloth_diff_2k.jpg'), 'diffuse')

        # 5. Close-up cameras stay inside room bounds
        rooms = [{'id': 'kitchen', 'bounds': [0.0, 0.0, 3.0, 3.0]}]
        cl = [{'surface_entity_id': 'kitchen_counter', 'room_id': 'kitchen', 'pos_m': [2.8, 0.2, 0.9]}]
        cams = ovr.default_clutter_closeup_cameras(cl, width=640, height=360, rooms=rooms)
        self.assertEqual(len(cams), 1)
        cx, cy, _ = cams[0]['pos']
        self.assertTrue(0.15 <= cx <= 2.85 and 0.15 <= cy <= 2.85, f'camera escaped room bounds: {cams[0]["pos"]}')

        # 6. USD physics material, concave vessel approximation, and relative asset paths
        try:
            from pxr import Usd, UsdPhysics, UsdShade
        except ImportError:
            return
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            u_path = tdir / 'test_bowl.usdc'
            st = Usd.Stage.CreateNew(str(u_path))
            mdl_dir = pa.ensure_mdl_shaders(tdir)
            pa.author_procedural_asset_in_stage(
                st, '/World/Bowl', pa.build_procedural_asset('bowl', seed=0),
                pos_xyz=(0.0, 0.0, 0.0), yaw_rad=0.0, mdl_dir=mdl_dir, tex_dir=tdir / 'textures',
                opt_pbr=True, add_physics=True, friction_override=0.73,
            )
            st.GetRootLayer().Save()
            st2 = Usd.Stage.Open(str(u_path))
            pmat = st2.GetPrimAtPath('/World/Bowl/PhysicsMaterial')
            self.assertTrue(pmat.IsValid())
            self.assertAlmostEqual(float(UsdPhysics.MaterialAPI(pmat).GetStaticFrictionAttr().Get()), 0.73, places=3)
            body = st2.GetPrimAtPath('/World/Bowl/body')
            self.assertEqual(UsdPhysics.MeshCollisionAPI(body).GetApproximationAttr().Get(), 'convexDecomposition')
            sh = st2.GetPrimAtPath('/World/Looks/Procedural/World_Bowl_0_body/Shader')
            mdl_asset = str(sh.GetAttribute('info:mdl:sourceAsset').Get().path)
            self.assertTrue(mdl_asset.startswith('./mdl/'), f'expected portable relative MDL path, got {mdl_asset}')


if __name__ == '__main__':
    unittest.main()
