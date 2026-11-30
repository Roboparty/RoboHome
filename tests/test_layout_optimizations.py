"""Unit tests for joint_layout, support_regions, floor_cover_layout, and required_passage optimizations."""
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'src'
NATIVE = ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'
for p in (str(ROOT), str(NATIVE), str(NATIVE.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

import joint_layout as joint
import functional_layout as functional
import support_regions as sr
import passability


class LayoutOptimizationTests(unittest.TestCase):
    def test_centered_tv_fast_path_matches_exact_semantics(self):
        parent = dict(entity_id='console', role='media_console', center_xy_m=[0., 0.],
                      yaw_deg=0., canonical_front_axis='+Y', dimensions_m=[1.2, .4, .7],
                      source_functional_layout={'television_support': {'center_xy_m': [0.2, 0.0]}})
        tv = dict(entity_id='tv', role='television', support_entity_id='console',
                  support_relation='on_top', yaw_deg=0., dimensions_m=[.9, .2, .5])
        sofa_front = dict(entity_id='sofa', role='sofa', center_xy_m=[0.2, 3.0],
                          yaw_deg=180., canonical_front_axis='+Y', dimensions_m=[2.0, .9, .8])
        sofa_back = dict(sofa_front, center_xy_m=[0.2, -3.0], yaw_deg=0.)
        cands = [dict(canonical_front_axis=ax) for ax in ('+X', '-X', '+Y', '-Y') for _ in range(5)]
        req = dict(functional_layout_policy='source_attributes_v1', support_region_policy='mesh_union')
        rels = [
            dict(kind='faces', subject='sofa', object='tv', tolerance_deg=25.),
            dict(kind='faces', subject='tv', object='sofa', tolerance_deg=25.),
        ]
        # Compatible when sofa faces TV and TV faces sofa.
        self.assertEqual(joint.centered_tv_relation_errors(parent, {'sofa': sofa_front}, [(tv, cands)], rels, req), [])
        # Incompatible when sofa is behind console.
        errs = joint.centered_tv_relation_errors(parent, {'sofa': sofa_back}, [(tv, cands)], rels, req)
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]['reason'], 'centered_tv_relation_forward_check')
        self.assertEqual(errs[0]['relation'], rels[1])

    def test_floor_range_positions_snap_to_tight_counter_run_and_prune_off_wall(self):
        room = dict(room_id='kitchen', room_type='kitchen', bounds_m=[0., 0., 2.4, 2.2])
        plan = dict(rooms=[room], wall_height_m=2.8, wall_thickness_m=.2, doors=[], windows=[])
        # Counter on North wall, occupying x in [0.105, 1.505] -> leaves narrow 0.79m slot on the right.
        counter = dict(entity_id='counter', room_id='kitchen', role='kitchen_counter',
                       center_xy_m=[0.805, 1.795], yaw_deg=180., canonical_front_axis='+Y',
                       dimensions_m=[1.4, 0.6, 0.9], base_z_m=0., wall_anchor='N',
                       _inner=[0.105, 0.105, 2.295, 2.095])
        stove_entity = dict(entity_id='stove', room_id='kitchen', role='oven',
                            supported_by_entity_id='counter', support_relation='on_top',
                            center_xy_m=[0.8, 1.8], yaw_deg=0., base_z_m=0.9,
                            layout_relation='stir_fry_cooktop_on_counter')
        range_cand = dict(asset_id='range_1', canonical_front_axis='+Y', dimensions_m=[0.74, 0.60, 0.90])
        effective = functional.floor_range_entity(stove_entity, range_cand)
        self.assertEqual(effective.get('floor_range_counter_id'), 'counter')
        req = dict(search=dict(grid_step_m=0.4, critical_boundary_poses=False),
                   support_region_policy='mesh_union', functional_layout_policy='source_attributes_v1')
        poses = joint.positions(effective, range_cand, room, plan, {'counter': counter}, req)
        self.assertTrue(poses, 'Expected tight counter-run floor_range pose beside counter')
        for p in poses:
            self.assertEqual(p['wall_anchor'], 'N')
            self.assertEqual(functional.floor_range_run_errors(p, {'counter': counter}, joint.bounds), [])

    def test_record_conflict_evidence_indexed_preserves_counts_and_order(self):
        stats = {'conflict_evidence': []}
        declared = {'a', 'b', 'c'}
        for _ in range(50):
            joint.record_conflict_evidence(stats, 'a', [
                {'reason': 'furniture_collision', 'other': 'b'},
                {'reason': 'retained_window', 'window_id': 'w1'},
                {'reason': 'entity_relation', 'relation': {'subject': 'a', 'object': 'c'}},
            ], declared)
        self.assertEqual(stats['conflict_evidence'], [
            {'entity_id': 'a', 'entity_ids': ['a', 'b'], 'reason': 'furniture_collision', 'count': 50},
            {'entity_id': 'a', 'entity_ids': ['a'], 'reason': 'retained_window', 'count': 50},
            {'entity_id': 'a', 'entity_ids': ['a', 'c'], 'reason': 'entity_relation', 'count': 50},
        ])

    def test_support_regions_caches_inset_prepared_geometry(self):
        from shapely.geometry import box
        patch = {'geometry': box(-0.5, -0.5, 0.5, 0.5), 'maximum_height_deviation_m': 0.0}
        first = sr._inset_prepared(patch)
        second = sr._inset_prepared(patch)
        self.assertIs(first, second)
        self.assertTrue(first.covers(box(-0.2, -0.2, 0.2, 0.2)))

    def test_passability_precompute_matches_default(self):
        plan = {
            'rooms': [
                {'room_id': 'r1', 'bounds_m': [0., 0., 4., 4.]},
                {'room_id': 'r2', 'bounds_m': [4., 0., 8., 4.]},
            ],
            'doors': [
                {'door_id': 'ent', 'room_ids': ['r1'], 'wall_orientation': 'H', 'wall_line_m': 0., 'door_interval_m': [1.5, 2.5]},
                {'door_id': 'd12', 'room_ids': ['r1', 'r2'], 'wall_orientation': 'V', 'wall_line_m': 4., 'door_interval_m': [1.5, 2.5]},
            ],
            'wall_thickness_m': 0.2,
        }
        space = passability.free_space(plan, [], None)
        expected = passability.analyse_space(plan, space)
        pre = passability.precompute_plan(plan)
        actual = passability.analyse_space(plan, space, precomputed=pre)
        self.assertEqual(actual, expected)
        # Ensure plan itself stays pure JSON-serializable (no Shapely objects attached).
        import json
        json.dumps(plan)

    def test_relation_bounded_positions_prune_out_of_band_coffee_table_points(self):
        room = dict(room_id='living', room_type='living_room', bounds_m=[0., 0., 8., 8.])
        sofa = dict(entity_id='sofa', room_id='living', role='sofa',
                    center_xy_m=[4., 1.], yaw_deg=0., canonical_front_axis='+Y',
                    dimensions_m=[2.2, 0.9, 0.8], base_z_m=0., wall_anchor='S',
                    _inner=[0.105, 0.105, 7.895, 7.895])
        coffee = dict(entity_id='coffee_table', room_id='living', role='coffee_table',
                      center_xy_m=[4., 2.2], yaw_deg=0., base_z_m=0.)
        cand = dict(asset_id='ct_1', canonical_front_axis='+Y', dimensions_m=[1.0, 0.6, 0.45])
        rels = [
            dict(kind='in_front_of', subject='coffee_table', object='sofa', lateral_tolerance_m=0.6),
            dict(kind='distance', subject='coffee_table', object='sofa', minimum_m=0.8, maximum_m=2.0),
        ]
        plan = dict(rooms=[room], wall_height_m=2.8, wall_thickness_m=.2, doors=[], windows=[],
                    _compiled_relations_by_entity={'coffee_table': rels})
        req = dict(search=dict(grid_step_m=0.4, critical_boundary_poses=False),
                   support_region_policy='mesh_union', functional_layout_policy='source_attributes_v1')
        poses = joint.positions(coffee, cand, room, plan, {'sofa': sofa}, req)
        plan_unfiltered = dict(plan)
        plan_unfiltered.pop('_compiled_relations_by_entity')
        unfiltered = joint.positions(coffee, cand, room, plan_unfiltered, {'sofa': sofa}, req)
        self.assertTrue(poses)
        # Huge reduction in candidate poses while preserving 100% of relation-valid poses.
        self.assertLess(len(poses), len(unfiltered) // 5)
        valid_filtered = {
            (tuple(round(v, 4) for v in p['center_xy_m']), round(p['yaw_deg'], 3))
            for p in poses if not joint.relation_errors({'sofa': sofa, 'coffee_table': p}, rels)
        }
        valid_unfiltered = {
            (tuple(round(v, 4) for v in p['center_xy_m']), round(p['yaw_deg'], 3))
            for p in unfiltered if not joint.relation_errors({'sofa': sofa, 'coffee_table': p}, rels)
        }
        self.assertTrue(valid_filtered)
        self.assertEqual(valid_filtered, valid_unfiltered)

    def test_door_kinematics_approach_conflicts_detects_open_connections(self):
        import door_kinematics as dk
        plan = {
            'rooms': [
                {'room_id': 'kitchen', 'bounds_m': [0.0, 0.0, 1.82, 4.48]},
                {'room_id': 'dining', 'bounds_m': [0.23, 4.48, 6.23, 7.30]},
            ],
            'doors': [
                {'door_id': 'door__entry__dining', 'room_ids': ['dining'],
                 'wall_orientation': 'V', 'wall_line_m': 0.23, 'door_interval_m': [4.82, 5.82]},
            ],
            'topology_adjacencies': [
                {'room_ids': ['kitchen', 'dining'], 'open_connection': True,
                 'wall_orientation': 'H', 'wall_line_m': 4.48, 'open_interval_m': [0.525, 1.525]},
            ],
        }
        door = plan['doors'][0]
        # Low-hinge open leaf sits right across kitchen open connection approach.
        low_geom = {'door_leaf__door__entry__dining': [
            (0.345, 4.836, 0.01), (1.333, 4.881, 2.35),
        ]}
        # High-hinge open leaf sits far away at y ~ 5.8.
        high_geom = {'door_leaf__door__entry__dining': [
            (0.345, 5.760, 0.01), (1.333, 5.805, 2.35),
        ]}
        low_conflicts = dk._approach_conflicts(plan, door, low_geom, ['door_leaf__door__entry__dining'])
        high_conflicts = dk._approach_conflicts(plan, door, high_geom, ['door_leaf__door__entry__dining'])
        self.assertTrue(low_conflicts, 'Expected open_connection approach conflict for low hinge')
        self.assertEqual(high_conflicts, [])

    def test_collect_one_exports_attribute_index_cache_env(self):
        import importlib.util, tempfile
        collect_path = Path(__file__).resolve().parents[1] / 'tools/collection/collect_one.py'
        spec = importlib.util.spec_from_file_location('collect_one_opt_test', collect_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg = {'blender': str(t/'b'), 'rootfs': str(t/'r'), 'digest_cache': str(t/'cache/digest'), 'environment': {}}
            env = mod._env(cfg, case_id='c1', case=t/'case', log=t/'log', gpu='0', library=str(t/'lib.json'), cache=t/'cache/digest')
            self.assertEqual(env['RHG_ATTRIBUTE_INDEX_CACHE'], str((t/'cache/attribute_index').resolve()))
            cfg['attribute_index_cache'] = str(t/'custom_idx')
            env2 = mod._env(cfg, case_id='c1', case=t/'case', log=t/'log', gpu='0', library=str(t/'lib.json'), cache=t/'cache/digest')
            self.assertEqual(env2['RHG_ATTRIBUTE_INDEX_CACHE'], str((t/'custom_idx').resolve()))

    def test_floor_body_geometry_indexed_load_matches_full_load_and_detects_tampering(self):
        import hashlib, json, os, tempfile
        from unittest.mock import patch
        import floor_body_geometry as fbg
        producer_sha = hashlib.sha256((NATIVE / 'probe_floor_body_geometry.py').read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            src = t / 'source.json'
            records = {
                f'k{i}': {'identity': {'asset_id': f'a{i}', 'asset_sha256': 'x', 'runtime_sha256': 'y', 'canonical_transform': [1]},
                          'band_height_m': 0.2, 'triangles_xyz_m': [[[0, 0, 0], [1, 0, 0], [0, 1, 0]]]}
                for i in range(20)
            }
            src.write_text(json.dumps({'schema': 'rhg.floor_body_meshes.v1', 'producer_sha256': producer_sha, 'records': records}))
            src_sha = hashlib.sha256(src.read_bytes()).hexdigest()
            idx = t / 'index.json'
            idx.write_text(json.dumps({'schema': 'rhg.floor_body_mesh_index.v1', 'sources': [{'path': str(src), 'sha256': src_sha}]}))
            idx_ref = {'path': str(idx), 'sha256': hashlib.sha256(idx.read_bytes()).hexdigest()}
            wanted = {'k2', 'k15'}
            with patch.dict(os.environ, {'RHG_FLOOR_BODY_INDEX_CACHE': str(t / 'fb_cache')}):
                first = fbg.load(idx_ref, wanted_keys=wanted)
                second = fbg.load(idx_ref, wanted_keys=wanted)
                full = fbg.load(idx_ref)
            self.assertEqual(set(first), wanted)
            self.assertEqual(first, second)
            self.assertEqual(first, {k: full[k] for k in wanted})
            # Verify tampering with source bytes is still caught even with warm index cache.
            src.write_text(src.read_text() + ' ')
            with patch.dict(os.environ, {'RHG_FLOOR_BODY_INDEX_CACHE': str(t / 'fb_cache')}):
                with self.assertRaisesRegex(ValueError, 'Floor body evidence changed'):
                    fbg.load(idx_ref, wanted_keys=wanted)

    def test_style_candidate_pool_clone_json_preserves_isolation(self):
        from style_candidate_pools import _clone_json
        orig = {'needs': [{'entity_id': 'sofa', 'ranked_assets': [{'asset_id': 'a1', 'nested': [1, {'x': 2}]}]}]}
        cloned = _clone_json(orig)
        self.assertEqual(cloned, orig)
        cloned['needs'][0]['ranked_assets'][0]['nested'][1]['x'] = 999
        self.assertEqual(orig['needs'][0]['ranked_assets'][0]['nested'][1]['x'], 2)


if __name__ == '__main__':
    unittest.main()
