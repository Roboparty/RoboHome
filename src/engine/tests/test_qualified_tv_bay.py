"""Replay admitted case05 records and measured geometry, without touching its files."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'
if not NATIVE.is_dir():
    NATIVE = ROOT.parent / 'deliveries/RP-RoboHavenGen-mainline/releases/wholehouse-v25/engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(ROOT), str(NATIVE)]
from qualified_tv_bay import qualified_tv_bay_bbox_overlap


class ActualQualifiedTVBayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        case = Path(os.environ.get('RHG_TV_BAY_CASE', str(ROOT / 'engine/runs/threebed_cup_05')))
        attempt = case / 'execution/chain/round_01/attempt_01'
        out = attempt / 'generated/fullhome_asset_v16_000'
        if not (out / 'joint_search_report.json').is_file():
            raise unittest.SkipTest('Requires immutable actual case05 evidence on server')
        from layout_surface_feedback import attach
        from functional_asset_policy import attach as attach_functions
        from source_support import polygon_hull
        report = json.loads((out / 'joint_search_report.json').read_text())
        room = next(r for r in report['rooms'] if r['room_id'] == 'living')
        candidates = json.loads((out / '_candidate_snapshot.json').read_text())
        request = json.loads((attempt / 'request.json').read_text())
        runtime = json.loads((attempt / 'runtime.json').read_text())
        definitions = {e['entity_id']: e for e in request['entities']}
        poses = {}
        for eid in ('media_console', 'television'):
            actual = room['assignment_at_budget'][eid]
            candidate = next(c for c in candidates if c['asset_id'] == actual['asset_id'])
            rejected = report['candidate_rejections'].get(eid, [])
            if any(r.get('record_id') == candidate['pool_candidate_key'] for r in rejected):
                raise AssertionError('Fixture is not an admitted candidate')
            poses[eid] = dict(candidate, **definitions[eid])
            poses[eid].update(actual, entity_id=eid, uniform_scale=1., _inner=[.105, .105, 8.495, 5.395])
        parent, child = poses['media_console'], poses['television']
        index = json.loads(Path(runtime['prepared_support_surfaces']).read_text())
        rows = {}
        for ref in index['sources']:
            raw = Path(ref['path']).read_bytes()
            if hashlib.sha256(raw).hexdigest() != ref['sha256']:
                raise AssertionError('Measured support evidence hash changed')
            row = json.loads(raw)['records'].get(parent['pool_candidate_key'])
            if row:
                rows[parent['pool_candidate_key']] = dict(row, evidence_path=ref['path'], evidence_sha256=ref['sha256'])
        patch_value = os.environ.get('RHG_FUNCTIONAL_PATCH')
        if not patch_value:
            raise unittest.SkipTest('Set RHG_FUNCTIONAL_PATCH to the authenticated functional patch')
        patch = Path(patch_value)
        raw = patch.read_bytes()
        if hashlib.sha256(raw).hexdigest() != '3a4f24254d5c22e09c363dd968d7bfabbf85d961d81de954e5b06f939e6741c2':
            raise AssertionError('Qualified functional patch hash changed')
        record = next(r for r in json.loads(raw)['records'] if r['asset_id'] == parent['asset_id'])
        if (record['identity']['source']['sha256'] != parent['asset_sha256']
                or record['identity']['runtime']['sha256'] != parent['runtime_sha256']
                or record['identity']['canonical_transform']['matrix_row_major'] != parent['canonical_transform']):
            raise AssertionError('Qualified functional patch identity mismatch')
        parent = attach_functions(attach(parent, rows),
                                  {'functional_layout': record['attributes']['functional_layout']['value']}, request)
        points = child['source_support_geometry']['bottom_vertices_xyz_m']
        child['_layout_contact_hull'] = polygon_hull([(x, y) for x, y, z in points if z <= .005])
        cls.parent, cls.child = parent, child
        baseline = ROOT / 'native_patches/base/joint_layout.py'
        if baseline.is_file():
            spec = importlib.util.spec_from_file_location('_tv_bay_v25_baseline', baseline)
            cls.baseline = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.baseline)
        else:
            import joint_layout
            if hasattr(joint_layout, 'qualified_tv_bay_bbox_overlap'):
                raise AssertionError('Patched native source requires immutable native_patches/base/joint_layout.py')
            cls.baseline = joint_layout

    def test_actual_pair_exposes_reverse_recheck_failure(self):
        from support_regions import errors as support_errors
        from functional_asset_policy import errors as functional_errors
        from joint_layout import front_vector
        parent, child = copy.deepcopy(self.parent), copy.deepcopy(self.child)
        self.assertTrue(self.baseline.overlap_3d(parent, child))
        self.assertEqual(parent['_surface_feedback']['method'], 'actual_imported_upward_triangles_at_identity_pose')
        self.assertEqual(parent['_surface_feedback']['source_scale'], 1.)
        self.assertIsNone(parent.get('_support_obstacles'))
        self.assertEqual(support_errors(parent, copy.deepcopy(child)), [])
        self.assertEqual(functional_errors(child, {parent['entity_id']: parent}, {'rooms': []}, front_vector), [])
        self.assertFalse(self.baseline.measured_surface_bbox_overlap(parent, child))
        plan = dict(wall_height_m=3., doors=[], topology_adjacencies=[])
        self.assertEqual(self.baseline.placement_errors(child, {parent['entity_id']: parent}, plan, []), [])
        errors = self.baseline.placement_errors(parent, {child['entity_id']: child}, plan, [])
        self.assertIn({'reason': 'furniture_collision', 'other': 'television'}, errors)
        self.assertTrue(qualified_tv_bay_bbox_overlap(parent, child))
        self.assertTrue(any(qualified_tv_bay_bbox_overlap(a, b)
                            for a, b in ((parent, child), (child, parent))))
        self.assertEqual((parent, child), (self.parent, self.child))

    def test_patched_native_both_directions_and_no_blanket_child_exemption(self):
        import joint_layout
        if not hasattr(joint_layout, 'qualified_tv_bay_bbox_overlap'):
            self.skipTest('Awaiting intentional patch in new engine/source only')
        parent, child = copy.deepcopy(self.parent), copy.deepcopy(self.child)
        plan = dict(wall_height_m=3., doors=[], topology_adjacencies=[])
        self.assertEqual(joint_layout.placement_errors(parent, {child['entity_id']: child}, plan, []), [])
        self.assertEqual(joint_layout.placement_errors(child, {parent['entity_id']: parent}, plan, []), [])
        for variant in ('unsupported', 'not_tv', 'out_of_bay'):
            with self.subTest(variant=variant):
                bad = copy.deepcopy(child)
                if variant == 'unsupported':
                    bad.pop('supported_by_entity_id', None)
                    bad.pop('support_entity_id', None)
                elif variant == 'not_tv':
                    bad['role'] = 'cup'
                else:
                    bad['dimensions_m'][2] = 2.
                errors = joint_layout.placement_errors(parent, {bad['entity_id']: bad}, plan, [])
                self.assertIn({'reason': 'furniture_collision', 'other': 'television'}, errors)

    def test_fail_closed_for_unsupported_stale_synthetic_or_non_tv(self):
        def checks(p, c):
            c.pop('supported_by_entity_id', None)
            c.pop('support_entity_id', None)
        mutations = [checks,
                     lambda p, c: p['_surface_feedback']['identity'].update(asset_sha256='0'*64),
                     lambda p, c: p['_surface_feedback']['identity'].update(runtime_sha256='0'*64),
                     lambda p, c: p['_surface_feedback']['identity'].update(canonical_transform=[0.]*16),
                     lambda p, c: p['_surface_feedback'].update(method='prepared_source_support_plane_evidence'),
                     lambda p, c: p['_surface_feedback'].update(triangles_xyz_m=[]),
                     lambda p, c: p['_surface_feedback'].update(functional_surface_height_m=2.02),
                     lambda p, c: p.update(uniform_scale=1.1),
                     lambda p, c: c.update(uniform_scale=1.1),
                     lambda p, c: c.update(role='cup'),
                     lambda p, c: c.update(room_id='dining'),
                     lambda p, c: c.update(base_z_m=c['base_z_m']+.01),
                     lambda p, c: c.update(center_xy_m=[3.9, .318955575]),
                     lambda p, c: c.update(yaw_deg=180.),
                     lambda p, c: c.update(dimensions_m=[.7, .2, 2.]),
                     lambda p, c: p['source_functional_layout']['television_support'].update(free_volume_bounds_xyz_m=[[0., 0., 0.], [0., 1., 1.]]),
                     lambda p, c: p['source_functional_layout']['television_support']['free_volume_bounds_xyz_m'][0].__setitem__(0, float('nan')),
                     lambda p, c: c.update(base_z_m=float('inf'))]
        for i, mutate in enumerate(mutations):
            with self.subTest(case=i):
                parent, child = copy.deepcopy(self.parent), copy.deepcopy(self.child)
                mutate(parent, child)
                self.assertFalse(qualified_tv_bay_bbox_overlap(parent, child))


if __name__ == '__main__':
    unittest.main()
