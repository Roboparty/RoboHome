"""Room cameras must be usable eye-level perspectives, never cutaway proof."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
import importlib.util
import importlib
import json
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import visibility_plan as visibility

spec = importlib.util.spec_from_file_location('interior_renderer', ROOT / 'real_test/render_wholehouse.py')
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)
sys.path.insert(0, str(ROOT.parent))
remote = importlib.import_module(ROOT.name+'.real_test.remote_gpu_render')


def house():
    return dict(scene_id='test', source_sha256='a'*64, floor_plan=dict(rooms=[
        dict(room_id='bedroom', room_type='bedroom', bounds_m=[0, 0, 5, 4])]),
        entities=[dict(entity_id='bed', role='bed', room_id='bedroom',
                       center_xy_m=[2.5, 2.8], dimensions_m=[2, 2, .7], base_z_m=0, yaw_deg=0)])


class InteriorCameraTests(unittest.TestCase):
    def test_primary_views_are_two_level_eye_perspectives_inside_room(self):
        plan = visibility.build_visibility_plan(house())
        primary = [c for c in plan['cameras'] if c['required']]
        self.assertEqual(len(primary), 2)
        self.assertEqual({c['projection'] for c in primary}, {'PERSP'})
        self.assertTrue(all(c['room_ids'] == ['bedroom'] for c in primary))
        for camera in primary:
            x, y, z = camera['location']
            self.assertTrue(.2 < x < 4.8 and .2 < y < 3.8)
            self.assertAlmostEqual(z, 1.55)
            self.assertEqual(camera['target'][2], z)
            self.assertTrue(24 <= camera['lens_mm'] <= 35)
            self.assertEqual(camera['sensor_fit'], 'HORIZONTAL')
            self.assertEqual(camera['up'], [0, 0, 1])
            self.assertNotIn('ortho_scale', camera)
            self.assertLessEqual(camera['clip_start'], .05)
        self.assertGreater(math.dist(primary[0]['location'], primary[1]['location']), .5)

    def test_top_and_oblique_are_optional_diagnostics(self):
        cameras = visibility.build_visibility_plan(house())['cameras']
        for camera in cameras:
            if camera['camera_id'] in ('top', 'oblique'):
                self.assertFalse(camera['required'])
                self.assertEqual(camera['purpose'], 'diagnostic')

    def test_renderer_schedules_only_interior_views_unless_overviews_requested(self):
        plan = visibility.build_visibility_plan(house())
        defaults = renderer.parse_args(['--scene', _fixture_path('tmp/s'), '--output', _fixture_path('tmp/o')])
        self.assertFalse(defaults.diagnostic_overviews)
        schedule = renderer.camera_schedule(plan, defaults.diagnostic_overviews)
        self.assertEqual([c['projection'] for _, c in schedule], ['PERSP']*4)
        self.assertEqual([c['camera_id'] for _, c in schedule if c['required']],
                         ['room_bedroom', 'room_bedroom_alternative'])
        self.assertEqual([c['purpose'] for _, c in schedule if not c['required']],
                         ['target_coverage', 'target_coverage'])
        explicit = renderer.parse_args(['--scene', _fixture_path('tmp/s'), '--output', _fixture_path('tmp/o'),
                                       '--diagnostic-overviews'])
        schedule = renderer.camera_schedule(plan, explicit.diagnostic_overviews)
        self.assertEqual(len(schedule), 6)
        self.assertEqual({c['camera_id'] for _, c in schedule if c['purpose'] == 'diagnostic'},
                         {'top', 'oblique'})

    def test_missing_room_evidence_requests_interior_perspective_before_diagnostics(self):
        plan = visibility.build_visibility_plan(house())
        audit = visibility.audit_visibility(plan, None)
        self.assertEqual(audit['alternative_camera_ids'],
                         ['room_bedroom_alternative', 'target_bed_1', 'target_bed_2'])
        self.assertFalse(audit['passed'])

    def test_camera_origins_avoid_low_furniture_not_only_eye_height(self):
        for camera in visibility.build_visibility_plan(house())['cameras']:
            if not camera['required']:
                continue
            x, y, _ = camera['location']
            self.assertFalse(1.3 <= x <= 3.7 and 1.6 <= y <= 4.)

    def test_functional_group_is_the_focus_with_level_verticals(self):
        cameras = visibility.build_visibility_plan(house())['cameras']
        for camera in cameras:
            if camera['required']:
                self.assertIn('bed', camera['focus_entity_ids'])
                self.assertEqual(camera['target'][:2], [2.5, 2.8])

    def test_bed_anchor_is_not_displaced_by_secondary_desk_and_cabinets(self):
        manifest = house()
        for n in range(3):
            manifest['entities'].append(dict(entity_id='desk%d' % n, role='desk',
                room_id='bedroom', center_xy_m=[.4+n*.5, .4],
                dimensions_m=[.4, .4, .7], base_z_m=0))
        primary = visibility.build_visibility_plan(manifest)['cameras'][2]
        self.assertEqual(primary['focus_entity_ids'], ['bed'])
        self.assertEqual(primary['target'][:2], [2.5, 2.8])

    def test_primary_bed_footprint_and_headboard_fit_with_floor_context(self):
        primary = visibility.build_visibility_plan(house())['cameras'][2]
        location, target = primary['location'], primary['target']
        distance = math.dist(location[:2], target[:2])
        forward = [(target[i]-location[i])/distance for i in (0, 1)]
        right = [forward[1], -forward[0]]
        for x in (1.5, 3.5):
            for y in (1.8, 3.8):
                delta = [x-location[0], y-location[1]]
                depth = sum(a*b for a, b in zip(delta, forward))
                horizontal = sum(a*b for a, b in zip(delta, right))
                self.assertGreater(depth, 0)
                self.assertLess(abs(horizontal/depth*primary['lens_mm']/18), 1)
                for z in (0, .7):
                    vertical = ((z-location[2])/depth*primary['lens_mm']/36
                                -primary['shift_y'])*2/(720/1280)
                    self.assertLess(abs(vertical), 1)

    def test_kitchen_focus_includes_tall_hood_for_vertical_framing(self):
        manifest = house()
        manifest['entities'] = [dict(entity_id=role, role=role, room_id='bedroom',
            center_xy_m=[2.5, 3.6], dimensions_m=[1.5, .6, height], base_z_m=base)
            for role, height, base in (('cabinet', .9, 0), ('sink', .2, .9),
                                      ('oven', .05, .9), ('range_hood', .7, 1.5))]
        camera = visibility.build_visibility_plan(manifest)['cameras'][2]
        self.assertIn('range_hood', camera['focus_entity_ids'])
        self.assertGreater(camera['shift_y'], -.27)

    def test_fully_blocked_room_fails_instead_of_placing_camera_outside(self):
        manifest = house()
        manifest['entities'][0].update(center_xy_m=[2.5, 2], dimensions_m=[5, 4, 2.])
        with self.assertRaisesRegex(ValueError, 'safe interior camera'):
            visibility.build_visibility_plan(manifest)

    def test_rotated_or_world_bounds_obstacles_do_not_contain_origins(self):
        manifest = house()
        manifest['entities'][0]['world_bbox_m'] = [[0, 0, 0], [3.8, 4, 2.]]
        for camera in visibility.build_visibility_plan(manifest)['cameras']:
            if camera['required']:
                self.assertGreater(camera['location'][0], 4.)

    def test_missing_obstacle_pose_remains_explicitly_unverified(self):
        manifest = house()
        manifest['entities'][0].pop('center_xy_m')
        plan = visibility.build_visibility_plan(manifest)
        self.assertIn('bed', plan['camera_safety']['unmeasured_entity_ids'])
        self.assertFalse(plan['camera_safety']['mesh_clearance_verified'])

    def test_nonfinite_obstacle_pose_and_low_ceiling_fail_closed(self):
        manifest = house()
        manifest['entities'][0]['center_xy_m'][0] = math.nan
        with self.assertRaises(ValueError):
            visibility.build_visibility_plan(manifest)
        manifest = house()
        manifest['floor_plan']['wall_height_m'] = 1.6
        with self.assertRaises(ValueError):
            visibility.build_visibility_plan(manifest)

    def test_dedicated_readable_profile_is_bounded_and_denoised(self):
        profile = visibility.INTERIOR_RENDER_PROFILE
        self.assertEqual((profile['width'], profile['height']), (1280, 720))
        self.assertGreaterEqual(profile['samples'], 64)
        self.assertIs(profile['denoise'], True)
        self.assertTrue(0 < profile['time_budget_s'] <= 900)
        args = renderer.parse_args(['--scene', _fixture_path('tmp/scene'), '--output', _fixture_path('tmp/new')])
        self.assertEqual((args.width, args.height, args.samples), (1280, 720, 64))
        self.assertIs(args.denoise, True)

    def test_renderer_interprets_perspective_fields_without_ortho_scale(self):
        camera = dict(projection='PERSP', lens_mm=28., sensor_width_mm=36.,
                      sensor_fit='HORIZONTAL', shift_y=-.08, clip_start=.05, clip_end=50.)
        data = SimpleNamespace()
        renderer.configure_camera(data, camera)
        self.assertEqual(data.type, 'PERSP')
        self.assertEqual(data.lens, 28.)
        self.assertEqual(data.sensor_width, 36.)
        self.assertEqual(data.sensor_fit, 'HORIZONTAL')
        for field, value in (('lens_mm', 0), ('sensor_width_mm', math.nan), ('projection', 'PANO')):
            bad = dict(camera, **{field: value})
            with self.assertRaises(ValueError):
                renderer.configure_camera(SimpleNamespace(), bad)

    def test_renderer_keeps_legacy_ortho_interpretation(self):
        camera = dict(projection='ORTHO', ortho_scale=10., clip_start=.05, clip_end=50.)
        data = SimpleNamespace()
        renderer.configure_camera(data, camera)
        self.assertEqual(data.type, 'ORTHO')
        self.assertEqual(data.ortho_scale, 10.)

    def test_required_room_views_share_time_budget(self):
        self.assertEqual(renderer.view_time_budget(600., 14), 600./14)
        with self.assertRaises(ValueError):
            renderer.view_time_budget(0, 14)

    def test_remote_profile_and_perspective_comparison_are_consistent(self):
        args = remote.parse_args(['--scene', _fixture_path('tmp/s'), '--output', _fixture_path('tmp/o'),
                                  '--blender', _fixture_path('tmp/b'), '--gpu-uuid', 'GPU-test'])
        self.assertEqual(args.profile, 'interior')
        self.assertEqual(remote.render_profile(args.profile), visibility.INTERIOR_RENDER_PROFILE)
        plan = visibility.build_visibility_plan(house())
        self.assertTrue(remote._plan_matches(copy.deepcopy(plan), plan))
        bad = copy.deepcopy(plan)
        next(c for c in bad['cameras'] if c['required'])['lens_mm'] += 1
        self.assertFalse(remote._plan_matches(bad, plan))

    @unittest.skipUnless(importlib.util.find_spec('PIL'), 'Host Python/Pillow contact sheet test')
    def test_contact_sheet_contains_only_selected_room_perspectives(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            render = output/'render'
            render.mkdir()
            plan = visibility.build_visibility_plan(house())
            views = []
            for index, camera in enumerate(plan['cameras']):
                name = 'view_%d.png' % index
                Image.new('RGB', (1280, 720), (30+index*20, 80, 140)).save(render/name)
                views.append(dict(camera=camera, camera_id=camera['camera_id'], image=dict(path=name)))
            (render/'wholehouse_visibility_evidence.json').write_text(json.dumps(dict(views=views)))
            sheet = remote.write_interior_contact_sheet(output)
            self.assertEqual(sheet['selected_camera_ids'], ['room_bedroom'])
            self.assertEqual(sheet['room_ids'], ['bedroom'])
            self.assertTrue((output/sheet['path']).is_file())
            self.assertEqual(sheet['sha256'], remote.digest(output/sheet['path']))

    @unittest.skipUnless(importlib.util.find_spec('PIL'), 'Host Python/Pillow contact sheet test')
    def test_sheet_selects_measured_main_anchor_instead_of_occluded_first_view(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            render = output/'render'
            render.mkdir()
            views = []
            cameras = visibility.build_visibility_plan(house())['cameras'][2:]
            for index, camera in enumerate(cameras):
                name = 'view_%d.png' % index
                Image.new('RGB', (1280, 720), (40, 80, 140)).save(render/name)
                views.append(dict(camera=camera, camera_id=camera['camera_id'],
                    image=dict(path=name), target_pixels={'bed': 100 if index == 0 else 80000}))
            (render/'wholehouse_visibility_evidence.json').write_text(json.dumps(dict(views=views)))
            sheet = remote.write_interior_contact_sheet(output)
            self.assertEqual(sheet['selected_camera_ids'], ['room_bedroom_alternative'])
            self.assertEqual(sheet['selected_images'][0]['path'], 'render/view_1.png')

    @unittest.skipUnless(importlib.util.find_spec('PIL'), 'Host Python/Pillow integration test')
    def test_production_renderer_writes_selection_when_coverage_fails(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp).resolve()/'source', Path(tmp).resolve()/'render'
            source.mkdir()
            manifest = house()
            manifest.pop('source_sha256')
            (source/'composition_manifest.runtime.json').write_text(json.dumps(manifest))
            (source/'test.blend').write_bytes(b'test fixture, never opened by Blender')
            fake_bpy = SimpleNamespace(ops=SimpleNamespace(wm=SimpleNamespace(
                open_mainfile=lambda **kwargs: None)), app=SimpleNamespace(version_string='fixture'))
            elapsed = [0.]
            def view(_bpy, camera, directory, plan, _indices, binding, _budget, _room_indices=None):
                # Formal case02 saved all views at ~604s but failed its 600s gate.
                elapsed[0] += 302.
                directory.mkdir()
                image = directory/'rgb.png'
                Image.new('RGB', (1280, 720), (50, 80, 120)).save(image)
                result = dict(camera_id=camera['camera_id'], camera=camera, rendered=True,
                    mask_source='object_index', target_pixels={'bed': 15000 if not
                    camera['camera_id'].endswith('_alternative') else 264000}, **binding)
                for key, path in [('image', image), ('depth', directory/'depth.exr'),
                                  ('object_index', directory/'index.exr'),
                                  ('material_index', directory/'material.exr')]:
                    if key != 'image':
                        path.write_bytes(b'fixture measurement, never actual EXR evidence')
                    result[key] = dict(path=path.relative_to(output).as_posix(),
                        sha256=renderer.digest(path), decoded=True, dimensions=[1280,720])
                result['image']['nonblank'] = True
                result['depth'].update(valid_pixels=900000, min_m=1., max_m=10.)
                return result
            args = renderer.parse_args(['--scene', str(source), '--output', str(output)])
            with patch.dict(sys.modules, {'bpy': fake_bpy}), \
                    patch.object(renderer.time, 'monotonic', side_effect=lambda: elapsed[0]), \
                    patch.object(renderer, 'configure', return_value={}), \
                    patch.object(renderer, 'assign_indices', return_value=({'bed': 1}, {})), \
                    patch.object(renderer, 'assign_room_indices', return_value=({'bedroom':1}, {})), \
                    patch.object(renderer, 'render_view', side_effect=view), \
                    patch.object(renderer, 'audit_visibility', return_value=dict(passed=False,
                        status='pending', alternative_camera_ids=['room_bedroom_alternative'])):
                result = renderer.run(args)
            self.assertIs(result['passed'], False)
            self.assertIs(result['render_completed'], True, result)
            self.assertIs(result['source_unchanged'], True)
            self.assertNotIn('error_type', result, result)
            selection = json.loads((output/'selectedroomviews.json').read_text())
            self.assertEqual(selection['selected_camera_ids'], ['room_bedroom_alternative'])
            image = selection['selected_images'][0]
            self.assertEqual(image['sha256'], remote.digest(output/image['path']))
            self.assertEqual(image['anchor_pixels'], {'bed': 264000})
            with Image.open(output/'interior_contact_sheet.png') as sheet:
                self.assertEqual(sheet.size, (640,392))
            self.assertEqual(result['review_artifacts_sha256']['selectedroomviews.json'],
                             remote.digest(output/'selectedroomviews.json'))

    @unittest.skipUnless(importlib.util.find_spec('bpy'), 'Blender camera data test')
    def test_actual_blender_camera_data_has_requested_lens_and_verticals(self):
        import bpy
        from mathutils import Vector
        camera = next(c for c in visibility.build_visibility_plan(house())['cameras'] if c['required'])
        data = bpy.data.cameras.new('interior_test')
        try:
            renderer.configure_camera(data, camera)
            rotation = (Vector(camera['target'])-Vector(camera['location'])).to_track_quat('-Z', 'Y')
            up = rotation @ Vector((0, 1, 0))
            self.assertGreater(up.z, .999999)
            self.assertAlmostEqual(data.angle_x, 2*math.atan(36/(2*camera['lens_mm'])), places=5)
            self.assertEqual(data.type, 'PERSP')
        finally:
            bpy.data.cameras.remove(data)


if __name__ == '__main__':
    unittest.main(argv=[__file__])
