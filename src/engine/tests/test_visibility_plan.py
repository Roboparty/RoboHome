"""Visibility acceptance must be based on pixels from the current scene."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
import importlib.util
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from visibility_plan import build_visibility_plan, audit_visibility


def manifest(scale=1, offset=0):
    return {'scene_id': 'house', 'source_sha256': 'a' * 64,
            'floor_plan': {'wall_height_m': 3 * scale, 'rooms': [
                {'room_id': 'living', 'bounds_m': [offset, 0, offset + 8*scale, 4*scale]},
                {'room_id': 'kitchen', 'bounds_m': [offset+8*scale, 0, offset+12*scale, 4*scale]}]},
            'entities': [{'entity_id': 'table', 'room_id': 'living', 'role': 'table'},
                         {'entity_id': 'sink', 'room_id': 'kitchen', 'role': 'sink'}]}


def evidence(plan, masks=True):
    def artifact(name):
        return dict(path=name, sha256='c'*64, decoded=True,
                    dimensions=[plan['width'], plan['height']])

    return {'schema': 'rhg.wholehouse-visibility-evidence.v1',
            'scene_id': plan['scene_id'], 'source_sha256': plan['source_sha256'],
            'source_sha256_after': plan['source_sha256'],
            'source_manifest_sha256': plan.get('source_manifest_sha256') or 'd'*64,
            'renderer': 'BLENDER_CYCLES', 'source_unchanged': True,
            'files_sha256': {p: 'c'*64 for p in ('rgb.png', 'depth.exr', 'index.exr')},
            'object_index_map': {t: i+1 for i, t in enumerate(plan['target_ids'])},
            'views': [dict(camera_id=c['camera_id'], camera=c,
                           scene_id=plan['scene_id'], source_sha256=plan['source_sha256'],
                           source_manifest_sha256=plan.get('source_manifest_sha256') or 'd'*64,
                           rendered=True, image=dict(artifact('rgb.png'), nonblank=True),
                           depth=dict(artifact('depth.exr'), valid_pixels=100,
                                      min_m=1., max_m=10.),
                           object_index=artifact('index.exr'),
                           room_ids=c['room_ids'],
                           **({'mask_source': 'object_index',
                               'target_pixels': {t: 12 for t in c['target_ids']}} if masks else {}))
                      for c in plan['cameras'] if c['required']]}


class VisibilityPlanTests(unittest.TestCase):
    def test_digest_supports_python310_without_file_digest(self):
        runner = load_runner()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'saved.blend'
            path.write_bytes(b'saved-scene-bytes')
            with patch.object(hashlib, 'file_digest', None, create=True):
                self.assertEqual(runner.digest(path), hashlib.sha256(path.read_bytes()).hexdigest())

    def test_scaled_translated_floorplan_and_portrait_fit(self):
        a = build_visibility_plan(manifest())
        b = build_visibility_plan(manifest(10, 100), width=540, height=960)
        self.assertEqual(b['bounds_m'], [[100., 0., 0.], [220., 40., 30.]])
        self.assertEqual(b['target_ids'], ['sink', 'table'])
        self.assertEqual(len(b['required_camera_ids']), 4)
        self.assertGreater(b['cameras'][0]['ortho_scale'], a['cameras'][0]['ortho_scale']*10)
        self.assertEqual(b['cameras'][0]['target'], [160., 20., 15.])

    def test_actual_mesh_bounds_expand_wholehouse(self):
        m = manifest()
        m['world_bounds_m'] = [[-7, -6, -1], [20, 9, 8]]
        self.assertEqual(build_visibility_plan(m)['bounds_m'], m['world_bounds_m'])

    def test_missing_or_partial_evidence_never_passes(self):
        from test_room_structure_visibility import structure_evidence
        p = build_visibility_plan(manifest())
        self.assertFalse(audit_visibility(p, {})['passed'])
        e = structure_evidence(p)
        e['views'] = e['views'][:1]
        result = audit_visibility(p, e)
        self.assertFalse(result['passed'])
        self.assertEqual(len(result['missing_camera_ids']), 3)
        self.assertEqual(result['uncovered_room_ids'], ['living'])

    def test_stale_source_rejected_at_receipt_and_view_level(self):
        p = build_visibility_plan(manifest())
        for level in ('receipt', 'view'):
            e = evidence(p)
            (e if level == 'receipt' else e['views'][0])['source_sha256'] = 'b'*64
            self.assertEqual(audit_visibility(p, e)['status'], 'failed')

    def test_projection_is_not_occlusion_proof(self):
        p = build_visibility_plan(manifest())
        e = evidence(p, masks=False)
        for v in e['views']:
            v['all_corners_in_frame'] = True
        r = audit_visibility(p, e)
        self.assertEqual(r['status'], 'pending')
        self.assertFalse(r['passed'])
        self.assertEqual(r['target_visibility']['table'], 'unknown')

    def test_mask_zero_demands_alternative_not_removal(self):
        p = build_visibility_plan(manifest())
        e = evidence(p)
        for v in e['views']:
            v['target_pixels'] = {t: 0 for t in v['target_pixels']}
        r = audit_visibility(p, e)
        self.assertFalse(r['passed'])
        self.assertTrue(r['alternative_camera_ids'])
        self.assertEqual(r['target_visibility']['table'], 'not_visible')

    def test_complete_pixels_pass_blank_and_camera_mismatch_fail(self):
        from test_room_structure_visibility import structure_evidence
        p = build_visibility_plan(manifest())
        e = structure_evidence(p)
        self.assertTrue(audit_visibility(p, e)['passed'])
        for field in ('blank', 'camera', 'duplicate'):
            broken = copy.deepcopy(e)
            if field == 'blank':
                broken['views'][0]['image']['nonblank'] = False
            elif field == 'camera':
                broken['views'][0]['camera']['location'][0] += 10
            else:
                broken['views'].append(broken['views'][0])
            self.assertFalse(audit_visibility(p, broken)['passed'])

    def test_missing_hash_never_passes(self):
        m = manifest()
        del m['source_sha256']
        p = build_visibility_plan(m)
        self.assertFalse(audit_visibility(p, evidence(p))['passed'])

    def test_invalid_hash_and_mutated_source_cannot_qualify(self):
        for sha in ('z'*64, 'a'*63, 5):
            m = manifest()
            m['source_sha256'] = sha
            p = build_visibility_plan(m)
            self.assertFalse(audit_visibility(p, evidence(p))['passed'])
        p = build_visibility_plan(manifest())
        e = evidence(p)
        e['source_sha256_after'] = 'b'*64
        self.assertEqual(audit_visibility(p, e)['status'], 'failed')

    def test_manifest_binding_detects_different_inventory_same_blend(self):
        m = manifest()
        m['source_manifest_sha256'] = 'e'*64
        p = build_visibility_plan(m)
        e = evidence(p)
        e['source_manifest_sha256'] = 'f'*64
        self.assertEqual(audit_visibility(p, e)['status'], 'failed')

    def test_depth_and_index_artifacts_are_required(self):
        p = build_visibility_plan(manifest())
        for key in ('depth', 'object_index'):
            e = evidence(p)
            for v in e['views']:
                del v[key]
            self.assertFalse(audit_visibility(p, e)['passed'])
        e = evidence(p)
        e['views'][0]['depth']['valid_pixels'] = 0
        self.assertFalse(audit_visibility(p, e)['passed'])

    def test_oversubscribed_pixels_and_ambiguous_entity_indices_fail(self):
        p = build_visibility_plan(manifest())
        for bad in ('oversubscribed', 'duplicate_index', 'unmapped', 'bool_pixels'):
            e = evidence(p)
            if bad == 'oversubscribed':
                e['views'][0]['target_pixels'] = {t: p['width']*p['height'] for t in p['target_ids']}
            elif bad == 'duplicate_index':
                e['object_index_map']['table'] = e['object_index_map']['sink']
            elif bad == 'unmapped':
                del e['object_index_map']['table']
            else:
                e['views'][0]['target_pixels']['table'] = True
            self.assertEqual(audit_visibility(p, e)['status'], 'failed', bad)

    def test_malformed_receipts_fail_closed_without_raising(self):
        p = build_visibility_plan(manifest())
        for broken in ([], {'views': None}, {'views': [None]}, {'views': [{'camera_id': []}]}):
            self.assertFalse(audit_visibility(p, broken)['passed'])
        for field, value in (('image', None), ('target_pixels', []), ('depth', [])):
            e = evidence(p)
            e['views'][0][field] = value
            self.assertEqual(audit_visibility(p, e)['status'], 'failed')

    def test_wrong_schema_or_failed_render_receipt_never_passes(self):
        p = build_visibility_plan(manifest())
        for key, value in (('schema', 'other.v1'), ('passed', False), ('error', 'render cancelled'),
                           ('error_type', 'RenderError')):
            e = evidence(p)
            e[key] = value
            self.assertEqual(audit_visibility(p, e)['status'], 'failed')

    def test_explicitly_incomplete_receipt_cannot_pass_with_all_required_views(self):
        p = build_visibility_plan(manifest())
        e = evidence(p)
        e['render_completed'] = False
        self.assertFalse(audit_visibility(p, e)['passed'])

    def test_nonboolean_success_field_is_a_schema_failure(self):
        p = build_visibility_plan(manifest())
        for value in (0, 1, 'false', None):
            e = evidence(p)
            e['passed'] = value
            self.assertEqual(audit_visibility(p, e)['status'], 'failed')

    def test_stale_view_manifest_and_depth_range_are_rejected(self):
        m = manifest()
        m['source_manifest_sha256'] = 'd'*64
        p = build_visibility_plan(m)
        for bad in ('view_manifest', 'nan_depth', 'bool_depth'):
            e = evidence(p)
            if bad == 'view_manifest':
                e['views'][0]['source_manifest_sha256'] = 'b'*64
            elif bad == 'nan_depth':
                e['views'][0]['depth']['max_m'] = float('nan')
            else:
                e['views'][0]['depth']['valid_pixels'] = True
            self.assertEqual(audit_visibility(p, e)['status'], 'failed')

    def test_file_hash_bindings_cannot_be_missing_stale_or_escape_output(self):
        p = build_visibility_plan(manifest())
        for bad in ('missing', 'stale', 'escape', 'decode_failed'):
            e = evidence(p)
            if bad == 'missing':
                e['files_sha256'] = {}
            elif bad == 'stale':
                e['files_sha256']['rgb.png'] = 'b'*64
            elif bad == 'escape':
                e['files_sha256']['../source.blend'] = 'b'*64
            else:
                e['views'][0]['object_index']['decoded'] = False
            self.assertFalse(audit_visibility(p, e)['passed'], bad)

    def test_unknown_room_mask_claim_cannot_replace_entity_pixels(self):
        m = manifest()
        m['entities'] = []
        p = build_visibility_plan(m)
        e = evidence(p)
        for v in e['views']:
            v['room_mask_pixels'] = {'living': 100, 'kitchen': 100}
        self.assertFalse(audit_visibility(p, e)['passed'])

    def test_supplied_plan_matches_exact_sources_and_cameras(self):
        runner = load_runner()
        m = manifest()
        m.pop('source_sha256')
        source, manifest_sha = 'a'*64, 'b'*64
        p = build_visibility_plan(dict(m, source_sha256=source, source_manifest_sha256=manifest_sha),
                                  width=540, height=960)
        with tempfile.TemporaryDirectory() as tmp:
            plan_file = Path(tmp)/'final.json'
            args = runner.parse_args(['--scene', _fixture_path('tmp/in'), '--output', _fixture_path('tmp/out'), '--plan', str(plan_file)])
            plan_file.write_text(json.dumps(p))
            self.assertEqual(runner.resolve_plan(args, m, source, manifest_sha), p)
            for field in ('source_sha256', 'source_manifest_sha256', 'scene_id', 'bounds_m', 'cameras'):
                changed = copy.deepcopy(p)
                if field == 'cameras':
                    changed[field][0]['location'][0] += 1
                elif field == 'bounds_m':
                    changed[field][1][0] += 1
                else:
                    changed[field] = 'stale'
                plan_file.write_text(json.dumps(changed))
                with self.assertRaises(ValueError, msg=field):
                    runner.resolve_plan(args, m, source, manifest_sha)
            self.assertEqual(plan_file.read_text(), json.dumps(changed))

    def test_valid_source_failure_retains_exact_manifest_hash_and_final_plan(self):
        runner = load_runner()
        with tempfile.TemporaryDirectory() as tmp:
            scene, output = Path(tmp)/'scene', Path(tmp)/'output'
            scene.mkdir()
            m = manifest()
            m.pop('source_sha256')
            raw = json.dumps(m, indent=3)+'\n'
            manifest_file = scene/'composition_manifest.runtime.json'
            manifest_file.write_text(raw)
            (scene/'house.blend').write_bytes(b'fixture: not opened')
            args = runner.parse_args(['--scene', str(scene), '--output', str(output)])
            # Failure injection is limited to the native boundary; real input
            # hashing, planning, receipts and integrity checks execute normally.
            with patch.dict(sys.modules, {'bpy': None}):
                result = runner.run(args)
            self.assertFalse(result['passed'])
            self.assertTrue(result['source_unchanged'])
            self.assertEqual(result['error_type'], 'ModuleNotFoundError')
            self.assertEqual(result['source_manifest_sha256'], hashlib.sha256(raw.encode()).hexdigest())
            final_plan = json.loads((output/'visibility_plan.json').read_text())
            self.assertEqual(final_plan['source_manifest_sha256'], result['source_manifest_sha256'])
            self.assertEqual(manifest_file.read_text(), raw)
            self.assertTrue((output/'failure_traceback.txt').is_file())

    def test_output_inside_scene_is_rejected_without_creating_files(self):
        runner = load_runner()
        with tempfile.TemporaryDirectory() as tmp:
            args = runner.parse_args(['--scene', tmp, '--output', str(Path(tmp)/'render')])
            with self.assertRaises(ValueError):
                runner.run(args)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_native_boundary_mutation_is_reported_without_restoring_source(self):
        runner = load_runner()
        with tempfile.TemporaryDirectory() as tmp:
            scene, output = Path(tmp)/'scene', Path(tmp)/'output'
            scene.mkdir()
            m = manifest()
            m.pop('source_sha256')
            (scene/'composition_manifest.runtime.json').write_text(json.dumps(m))
            blend = scene/'house.blend'
            blend.write_bytes(b'before')

            def interrupted_load(**kwargs):
                blend.write_bytes(b'changed by external native boundary')
                raise RuntimeError('injected native failure')

            boundary = SimpleNamespace(ops=SimpleNamespace(wm=SimpleNamespace(open_mainfile=interrupted_load)))
            args = runner.parse_args(['--scene', str(scene), '--output', str(output)])
            with patch.dict(sys.modules, {'bpy': boundary}):
                result = runner.run(args)
            self.assertFalse(result['passed'])
            self.assertFalse(result['source_unchanged'])
            self.assertEqual(result['error_type'], 'SourceIntegrityError')
            self.assertNotEqual(result['source_sha256'], result['source_sha256_after'])
            self.assertEqual(blend.read_bytes(), b'changed by external native boundary')
            self.assertFalse(json.loads((output/'wholehouse_visibility_evidence.json').read_text())['passed'])

    def test_flat_colored_image_is_blank_and_corrupt_pixels_fail(self):
        runner = load_runner()
        flat = [0.2, 0.5, 0.8, 1.0]*4
        self.assertFalse(runner.measure_rgb(flat, 2, 2, 4)['nonblank'])
        flat[:4] = [0.8, 0.1, 0.2, 1.0]
        self.assertTrue(runner.measure_rgb(flat, 2, 2, 4)['nonblank'])
        flat[0] = float('nan')
        with self.assertRaises(ValueError):
            runner.measure_rgb(flat, 2, 2, 4)

    def test_object_index_counts_use_decoded_depth_and_reject_fractional_ids(self):
        runner = load_runner()
        measured = runner.measure_passes([0., 1., 1., 2.], [1e10, 2., 3., 4.],
                                          2, 2, {'table': 1, 'sink': 2}, 100.)
        self.assertEqual(measured['target_pixels'], {'table': 2, 'sink': 1})
        self.assertEqual(measured['depth']['valid_pixels'], 3)
        for indices, depths in (([0., 1.5, 1., 2.], [1e10, 2., 3., 4.]),
                                ([0., 1., 1., 2.], [1e10, 2., float('nan'), 4.])):
            with self.assertRaises(ValueError):
                runner.measure_passes(indices, depths, 2, 2, {'table': 1, 'sink': 2}, 100.)

    def test_invalid_bounds_and_dimensions_rejected(self):
        for m in ({}, {'floor_plan': {'rooms': [{'room_id': 'x', 'bounds_m': [1, 0, 0, 2]}]}}):
            with self.assertRaises(ValueError):
                build_visibility_plan(m)
        with self.assertRaises(ValueError):
            build_visibility_plan(manifest(), width=0)

    def test_runner_imports_without_blender_and_parses_requested_cli(self):
        runner = load_runner()
        a = runner.parse_args(['--scene', _fixture_path('tmp/in'), '--output', _fixture_path('tmp/out'), '--device', 'CPU'])
        self.assertEqual((a.width, a.height, a.samples, a.gpu_backend), (1280, 720, 64, 'OPTIX'))
        self.assertGreater(a.time_budget_s, 0)

    def test_runner_retains_failure_receipt_and_preserves_source(self):
        runner = load_runner()
        with tempfile.TemporaryDirectory() as tmp:
            scene, output = Path(tmp)/'scene', Path(tmp)/'output'
            scene.mkdir()
            (scene/'composition_manifest.runtime.json').write_text(json.dumps(manifest()))
            blend = scene/'house.blend'
            blend.write_bytes(b'synthetic bytes, never a Blender scene')
            before = {p.name: p.read_bytes() for p in scene.iterdir()}
            args = runner.parse_args(['--scene', str(scene), '--output', str(output), '--device', 'CPU'])
            result = runner.run(args)
            self.assertFalse(result['passed'])
            self.assertIn('hash', result['error'].lower())
            self.assertEqual(result['source_sha256'], hashlib.sha256(blend.read_bytes()).hexdigest())
            self.assertTrue(result['source_unchanged'])
            self.assertEqual({p.name: p.read_bytes() for p in scene.iterdir()}, before)
            self.assertEqual(json.loads((output/'wholehouse_visibility_evidence.json').read_text()), result)
            with self.assertRaises(FileExistsError):
                runner.run(args)

    def test_cli_help_and_argument_validation_from_other_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            command = [sys.executable, '-B', str(ROOT/'real_test/render_wholehouse.py')]
            helped = subprocess.run(command+['--help'], cwd=tmp, capture_output=True, text=True)
            self.assertEqual(helped.returncode, 0, helped.stderr)
            invalid = subprocess.run(command+['--scene', _fixture_path('tmp/in'), '--output', _fixture_path('tmp/out'),
                                              '--width', '0'], cwd=tmp, capture_output=True, text=True)
            self.assertEqual(invalid.returncode, 2, invalid.stderr)


def load_runner():
    spec = importlib.util.spec_from_file_location('wholehouse_runner', ROOT/'real_test/render_wholehouse.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


if __name__ == '__main__':
    unittest.main()
