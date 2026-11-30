"""Remote runner contracts only: no GPU, Blender, SSH or network launches."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
import importlib
import json
import math
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine.visibility_plan import build_visibility_plan, audit_visibility

try:
    remote = importlib.import_module('engine.real_test.remote_gpu_render')
except ModuleNotFoundError as error:
    if error.name != 'engine.real_test.remote_gpu_render':
        raise
    remote = None


GPU = 'GPU-11111111-2222-3333-4444-555555555555'


def gpu_xml(memory='12 MiB', utilization='0 %', processes='', uuid=GPU):
    return ('<nvidia_smi_log><gpu><uuid>' + uuid + '</uuid>'
        '<fb_memory_usage><used>' + memory + '</used></fb_memory_usage>'
        '<utilization><gpu_util>' + utilization + '</gpu_util></utilization>'
        '<processes>' + processes + '</processes></gpu></nvidia_smi_log>')


class RemoteGPURenderTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(remote, 'Remote GPU renderer runner is not implemented')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.scene = self.root / 'copied scene'
        self.scene.mkdir()
        self.blend = self.scene / 'house.blend'
        self.blend.write_bytes(b'packed furnished scene fixture only')
        self.blend_sha = remote.digest(self.blend)
        self.manifest = dict(scene_id='house', floor_plan=dict(rooms=[dict(
            room_id='living', bounds_m=[0, 0, 5, 5])]),
            entities=[dict(entity_id='chair', room_id='living', role='chair')])
        self.write(self.scene / 'composition_manifest.runtime.json', self.manifest)
        self.audit = dict(scene_id='house', passed=True, packed_image_count=1,
            packed_image_resources=[dict(image_name='fabric', packed_sha256='a' * 64,
                packed_bytes=123, source_filepath=_fixture_path('absent/original/fabric.png'))],
            external_resource_sha256={_fixture_path('absent/original/fabric.png'): 'a' * 64})
        self.audit_path = self.write(self.scene / 'real_asset_import_audit.json', self.audit)
        self.verification = dict(scene_id='house', passed=True, failures=[], entity_count=1,
            blend_sha256=self.blend_sha, import_audit_sha256=remote.digest(self.audit_path),
            active_resources=[dict(image_name='fabric', packed=True,
                                   packed_sha256='a' * 64, size=[32, 32])])
        self.write(self.scene / 'saved_blend_verification.json', self.verification)
        self.blender = self.root / 'blender fixture'
        self.blender.write_text('not an executable Blender')
        self.blender.chmod(0o700)
        self.renderer = self.root / 'renderer fixture.py'
        self.renderer.write_text('# fixture renderer; never executed\n')
        self.args = SimpleNamespace(scene=self.scene, output=self.root / 'output',
            blender=self.blender, gpu_uuid=GPU, timeout_s=900., renderer=self.renderer)
        self.process = dict(exit_code=0, timed_out=False, cleanup_passed=True,
                            cleanup=dict(complete=True), elapsed_s=.1)
        self.render_mutation = None
        self.render_postmutation = None
        self.occluded = False

    def write(self, path, data):
        path.write_text(json.dumps(data))
        return path

    def command(self, argv, cwd, log, timeout):
        self.launched = (argv, cwd, log, timeout, dict(os.environ))
        Path(log).write_text('mock bounded Blender execution\n')
        output = Path(argv[argv.index('--output') + 1])
        output.mkdir()
        manifest_sha = remote.digest(self.scene / 'composition_manifest.runtime.json')
        binding = dict(scene_id='house', source_sha256=self.blend_sha,
                       source_manifest_sha256=manifest_sha)
        plan = build_visibility_plan(dict(self.manifest, source_sha256=self.blend_sha,
            source_manifest_sha256=manifest_sha), width=640, height=360)
        files = {}
        views = []
        for i, camera in enumerate(c for c in plan['cameras'] if c['required']):
            artifacts = {}
            for key, suffix in (('image', 'png'), ('depth', 'exr'), ('object_index', 'exr'), ('material_index', 'exr')):
                path = output / ('view_%02d_%s.%s' % (i, key, suffix))
                path.write_bytes(('fixture ' + key).encode())
                files[path.name] = remote.digest(path)
                artifacts[key] = dict(path=path.name, sha256=files[path.name],
                    decoded=True, dimensions=[640, 360])
            artifacts['image']['nonblank'] = True
            artifacts['depth'].update(valid_pixels=100, min_m=1., max_m=5.)
            views.append(dict(binding, camera_id=camera['camera_id'], camera=camera,
                rendered=True, mask_source='object_index', room_mask_source='material_index',
                room_pixels=dict(living=0 if self.occluded else 12),
                target_pixels=dict(chair=0 if self.occluded else 100), **artifacts))
        evidence = dict(binding, schema='rhg.wholehouse-visibility-evidence.v1',
            renderer='BLENDER_CYCLES', source_unchanged=True, render_completed=True,
            source_sha256_after=self.blend_sha, files_sha256=files,
            object_index_map=dict(chair=1), views=views, room_index_map=dict(living=1),
            room_structure=dict(binding, schema='rhg.room-floor-index.v1', passed=True,
                geometry_schema='rhg.legacy-room-floor.v1', room_bounds_m=plan['room_bounds_m'], region_room_ids=plan['floor_region_room_ids'],
                regions=dict(living=dict(object_name='floor__living', material_slots=[1],
                    index=1, top_face_count=1, top_face_area_m2=25.))),
            execution=dict(device='GPU', backend='CUDA', devices=['test device'], samples=8),
            physical_qualified=False, whole_task_acceptance=False)
        if self.render_mutation:
            self.render_mutation(evidence, output)
        audit = audit_visibility(plan, evidence)
        evidence['passed'] = audit['passed']
        self.write(output / 'visibility_plan.json', plan)
        self.write(output / 'visibility_audit.json', audit)
        self.write(output / 'wholehouse_visibility_evidence.json', evidence)
        if self.render_postmutation:
            self.render_postmutation(output)
        return copy.deepcopy(self.process)

    def run_case(self, xml=None, launch=None):
        with patch.object(remote, 'require_linux_supervisor'), \
                patch.object(remote.subprocess, 'run', return_value=subprocess.CompletedProcess(
                    ['nvidia-smi', '-q', '-x'], 0, xml or gpu_xml(), '')) as query, \
                patch.object(remote, 'execute_command', side_effect=launch or self.command) as command:
            result = remote.run(self.args)
        return result, query, command

    def test_complete_render_is_success_without_remote_external_texture_paths(self):
        result, query, command = self.run_case()
        self.assertTrue(result['passed'], result)
        self.assertTrue(result['render_completed'])
        self.assertTrue(result['source_unchanged'])
        self.assertFalse(result['appearance_qualified'])
        self.assertFalse(result['physical_qualified'])
        self.assertFalse(result['whole_task_acceptance'])
        self.assertNotIn('cache_seed', result)
        query.assert_called_once()
        command.assert_called_once()
        self.assertEqual(result['source_files_sha256'], remote.snapshot(self.scene))
        for name, sha in result['artifact_sha256'].items():
            self.assertEqual(remote.digest(self.args.output / name), sha)

    def cache_seed(self):
        seed = self.root / 'completed cuda cache'
        (seed / '4' / '3').mkdir(parents=True)
        (seed / '4' / '3' / 'kernel').write_bytes(b'completed JIT binary\x00\xff')
        (seed / 'index').write_bytes(b'cache index')
        self.args.cuda_cache_seed = seed
        return seed

    def test_cache_seed_copies_exact_bytes_to_independent_writable_directory(self):
        seed = self.cache_seed()
        before = remote.snapshot(seed)
        def launch(*args):
            destination = Path(os.environ['CUDA_CACHE_PATH'])
            self.assertEqual(destination, self.args.output / 'environment/cuda')
            self.assertEqual(remote.snapshot(destination), before)
            self.assertNotEqual((destination / 'index').stat().st_ino,
                                (seed / 'index').stat().st_ino)
            (destination / 'index').write_bytes(b'driver updates private index')
            return self.command(*args)
        result, _, _ = self.run_case(launch=launch)
        self.assertTrue(result['passed'], result)
        self.assertEqual(result['cache_seed'], dict(source=str(seed), files_sha256=before,
            copied=True, source_unchanged=True))
        self.assertEqual(remote.snapshot(seed), before)

    def test_cache_seed_cli_accepts_raw_directory_and_defaults_to_none(self):
        argv = ['--scene', str(self.scene), '--output', str(self.args.output),
                '--blender', str(self.blender), '--gpu-uuid', GPU]
        self.assertIsNone(getattr(remote.parse_args(argv), 'cuda_cache_seed', 'missing'))
        seed = self.cache_seed()
        self.assertEqual(remote.parse_args(argv + ['--cuda-cache-seed', str(seed)]).cuda_cache_seed, seed)

    def test_cache_seed_symlinks_and_special_files_block_before_gpu_probe(self):
        seed = self.cache_seed()
        variants = [seed / 'linked-file', seed / 'linked-directory', self.root / 'linked-root',
                    seed / 'pipe']
        for index, bad in enumerate(variants):
            with self.subTest(path=bad):
                self.args.output = self.root / ('bad-cache-%d' % index)
                self.args.cuda_cache_seed = seed
                if index == 3:
                    os.mkfifo(bad)
                else:
                    bad.symlink_to(seed / 'index' if index == 0 else seed,
                                   target_is_directory=index != 0)
                if index == 2:
                    self.args.cuda_cache_seed = bad
                result, query, command = self.run_case()
                self.assertFalse(result['passed'], result)
                query.assert_not_called()
                command.assert_not_called()
                bad.unlink()

    def test_cache_seed_source_mutation_during_copy_blocks_launch(self):
        seed = self.cache_seed()
        original_copy = shutil.copyfile
        def tampered_copy(source, destination, **kwargs):
            value = original_copy(source, destination, **kwargs)
            (seed / 'index').write_bytes(b'changed during copy')
            return value
        with patch.object(shutil, 'copyfile', side_effect=tampered_copy):
            result, query, command = self.run_case()
        self.assertFalse(result['passed'], result)
        self.assertFalse(result['cache_seed']['copied'])
        self.assertFalse(result['cache_seed']['source_unchanged'])
        query.assert_not_called()
        command.assert_not_called()

    def test_cache_seed_destination_corruption_during_copy_blocks_launch(self):
        self.cache_seed()
        original_copy = shutil.copyfile
        def corrupted_copy(source, destination, **kwargs):
            value = original_copy(source, destination, **kwargs)
            Path(destination).write_bytes(b'corrupted copy')
            return value
        with patch.object(shutil, 'copyfile', side_effect=corrupted_copy):
            result, query, command = self.run_case()
        self.assertFalse(result['passed'], result)
        self.assertFalse(result['cache_seed']['copied'])
        self.assertTrue(result['cache_seed']['source_unchanged'])
        query.assert_not_called()
        command.assert_not_called()

    def test_cache_seed_mutation_during_render_fails_even_with_complete_render(self):
        seed = self.cache_seed()
        self.render_mutation = lambda e, o: (seed / 'index').write_bytes(b'external mutation')
        result, _, command = self.run_case()
        command.assert_called_once()
        self.assertFalse(result['passed'], result)
        self.assertTrue(result['cache_seed']['copied'])
        self.assertFalse(result['cache_seed']['source_unchanged'])
        self.assertTrue(result['source_unchanged'])

    def test_cache_seed_deletion_is_checked_after_renderer_failure(self):
        seed = self.cache_seed()
        self.process['exit_code'] = 1
        self.render_mutation = lambda e, o: (seed / 'index').unlink()
        result, _, command = self.run_case()
        command.assert_called_once()
        self.assertFalse(result['passed'], result)
        self.assertFalse(result['cache_seed']['source_unchanged'])

    def test_occupied_selected_gpu_never_launches(self):
        for index, xml in enumerate((gpu_xml(memory='100 MiB'), gpu_xml(utilization='1 %'),
                gpu_xml(processes='<process_info><pid>42</pid></process_info>'))):
            self.args.output = self.root / ('occupied-%d' % index)
            with self.subTest(xml=xml):
                result, _, command = self.run_case(xml)
                self.assertFalse(result['passed'])
                command.assert_not_called()

    def test_unknown_or_malformed_gpu_measurement_is_rejected(self):
        for index, xml in enumerate((gpu_xml(memory='N/A'), gpu_xml(utilization='N/A'),
                gpu_xml(processes='N/A'), gpu_xml(uuid='GPU-other'), '<not-xml',
                gpu_xml().replace('<processes></processes>', ''))):
            self.args.output = self.root / ('unknown-%d' % index)
            with self.subTest(xml=xml):
                result, _, command = self.run_case(xml)
                self.assertFalse(result['passed'])
                command.assert_not_called()

    def test_gpu_is_selected_by_uuid_even_when_other_device_is_busy(self):
        other = gpu_xml(memory='80000 MiB', utilization='100 %', uuid='GPU-other')
        xml = other.replace('</nvidia_smi_log>', '') + gpu_xml().split('<nvidia_smi_log>')[1]
        result, _, _ = self.run_case(xml)
        self.assertTrue(result['passed'], result)
        self.assertEqual(result['gpu_preflight']['uuid'], GPU)

    def test_command_environment_and_bounds_are_explicit_and_restored(self):
        environment = dict(os.environ)
        result, _, _ = self.run_case()
        self.assertTrue(result['passed'], result)
        argv, cwd, _, timeout, env = self.launched
        self.assertEqual(argv, [str(self.blender), '--background', '--threads', '8',
            '--python-exit-code', '1', '--python', str(self.renderer), '--',
            '--scene', str(self.scene), '--output', str(self.args.output / 'render'),
            '--device', 'GPU', '--gpu-backend', 'CUDA', '--width', '640', '--height', '360',
            '--samples', '8', '--no-denoise', '--time-budget-s', '360.0'])
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 900.)
        self.assertEqual(cwd, self.args.output)
        self.assertEqual(env['CUDA_VISIBLE_DEVICES'], GPU)
        for key in ('TMPDIR', 'XDG_CACHE_HOME', 'BLENDER_USER_CONFIG', 'CUDA_CACHE_PATH'):
            self.assertTrue(Path(env[key]).is_relative_to(self.args.output))
        self.assertEqual(dict(os.environ), environment)

    def test_source_or_import_audit_mismatch_blocks_before_gpu_probe(self):
        self.audit['packed_image_count'] = 2
        self.write(self.audit_path, self.audit)
        result, query, command = self.run_case()
        self.assertFalse(result['passed'])
        query.assert_not_called()
        command.assert_not_called()

    def test_missing_or_unpacked_image_metadata_blocks(self):
        del self.verification['active_resources'][0]['packed']
        self.write(self.scene / 'saved_blend_verification.json', self.verification)
        result, query, command = self.run_case()
        self.assertFalse(result['passed'])
        query.assert_not_called()
        command.assert_not_called()

    def test_inconsistent_packed_image_metadata_is_rejected_even_when_audit_is_bound(self):
        original = copy.deepcopy(self.audit)
        for index, mutation in enumerate((
            lambda a: a.pop('packed_image_resources'),
            lambda a: a.update(packed_image_count=True),
            lambda a: a['packed_image_resources'][0].update(packed_bytes=0),
            lambda a: a['packed_image_resources'][0].update(packed_sha256='b' * 64),
            lambda a: a['packed_image_resources'].append(copy.deepcopy(a['packed_image_resources'][0])),
        )):
            self.args.output = self.root / ('bad-packing-%d' % index)
            audit = copy.deepcopy(original)
            mutation(audit)
            self.write(self.audit_path, audit)
            verification = dict(self.verification, import_audit_sha256=remote.digest(self.audit_path))
            self.write(self.scene / 'saved_blend_verification.json', verification)
            with self.subTest(index=index):
                result, query, command = self.run_case()
                self.assertFalse(result['passed'])
                query.assert_not_called()
                command.assert_not_called()

    def test_modified_blend_does_not_rebind_existing_verification(self):
        self.blend.write_bytes(b'changed scene')
        result, query, command = self.run_case()
        self.assertFalse(result['passed'])
        query.assert_not_called()
        command.assert_not_called()

    def test_source_mutation_during_launch_is_reported_without_restoring_bytes(self):
        def mutation(evidence, output):
            self.blend.write_bytes(b'unauthorized fixture mutation')
        self.render_mutation = mutation
        result, _, _ = self.run_case()
        self.assertFalse(result['passed'])
        self.assertFalse(result['source_unchanged'])
        self.assertEqual(self.blend.read_bytes(), b'unauthorized fixture mutation')
        self.assertEqual(result['artifact_sha256']['command.json'],
                         remote.digest(self.args.output / 'command.json'))

    def test_manifest_mutation_is_caught_independently_of_blend(self):
        self.render_mutation = lambda e, o: self.write(
            self.scene / 'composition_manifest.runtime.json', dict(self.manifest, extra='changed'))
        result, _, _ = self.run_case()
        self.assertFalse(result['passed'])
        self.assertFalse(result['source_unchanged'])
        self.assertEqual(result.get('source_blend_sha256_after'), self.blend_sha)
        self.assertNotEqual(result.get('source_manifest_sha256_after'), result['source_manifest_sha256'])

    def test_render_artifact_mutation_and_escape_are_rejected(self):
        for index, mutation in enumerate((
            lambda e, o: (o / e['views'][0]['image']['path']).write_bytes(b'tampered'),
            lambda e, o: e['files_sha256'].update({'../escape.png': 'b' * 64}),
            lambda e, o: e['views'].pop(),
            lambda e, o: e.update(render_completed=False),
            lambda e, o: e.update(source_manifest_sha256='b' * 64),
            lambda e, o: e['execution'].update(device='CPU'),
        )):
            self.args.output = self.root / ('bad-render-%d' % index)
            self.render_mutation = mutation
            with self.subTest(index=index):
                result, _, _ = self.run_case()
                self.assertFalse(result['passed'])

    def rewrite_render_plan(self, output, mutate):
        plan = json.loads((output / 'visibility_plan.json').read_text())
        mutate(plan)
        evidence = json.loads((output / 'wholehouse_visibility_evidence.json').read_text())
        cameras = {camera['camera_id']: camera for camera in plan['cameras']}
        for view in evidence['views']:
            view['camera'] = cameras[view['camera_id']]
        audit = audit_visibility(plan, {k: v for k, v in evidence.items() if k != 'passed'})
        evidence['passed'] = audit['passed']
        self.write(output / 'visibility_plan.json', plan)
        self.write(output / 'visibility_audit.json', audit)
        self.write(output / 'wholehouse_visibility_evidence.json', evidence)

    def test_camera_ortho_scale_one_ulp_python_sum_difference_is_accepted(self):
        for index, direction in enumerate((math.inf, -math.inf)):
            self.args.output = self.root / ('one-ulp-%d' % index)
            def mutate(plan):
                for camera in plan['cameras']:
                    if camera['projection'] == 'ORTHO':
                        camera['ortho_scale'] = math.nextafter(camera['ortho_scale'], direction)
            self.render_postmutation = lambda o: self.rewrite_render_plan(o, mutate)
            with self.subTest(direction=direction):
                result, _, _ = self.run_case()
                self.assertTrue(result['passed'], result.get('error'))

    def test_camera_ortho_scale_larger_or_invalid_changes_are_rejected(self):
        for index, replacement in enumerate((
            lambda n: math.nextafter(math.nextafter(n, math.inf), math.inf),
            lambda n: n + .001,
            lambda n: True,
            lambda n: 'same scale',
        )):
            self.args.output = self.root / ('invalid-scale-%d' % index)
            def mutate(plan):
                plan['cameras'][0]['ortho_scale'] = replacement(plan['cameras'][0]['ortho_scale'])
            self.render_postmutation = lambda o: self.rewrite_render_plan(o, mutate)
            with self.subTest(index=index):
                result, _, _ = self.run_case()
                self.assertFalse(result['passed'])

    def test_plan_source_camera_coverage_budget_and_field_inventory_remain_strict(self):
        mutations = (
            lambda p: p.update(source_sha256='b' * 64),
            lambda p: p.update(source_manifest_sha256='b' * 64),
            lambda p: p.update(width=641),
            lambda p: p.update(time_budget_s=301.),
            lambda p: p['target_min_pixels'].update(chair=2),
            lambda p: p['required_camera_ids'].pop(),
            lambda p: p['cameras'][2]['location'].__setitem__(0,
                math.nextafter(p['cameras'][2]['location'][0], math.inf)),
            lambda p: p['cameras'][2].update(required=False),
            lambda p: p['cameras'][2]['target_ids'].clear(),
            lambda p: p.update(unbound_context='unexpected'),
            lambda p: p['cameras'][2].pop('clip_end'),
        )
        for index, mutate in enumerate(mutations):
            self.args.output = self.root / ('strict-plan-%d' % index)
            self.render_postmutation = lambda o: self.rewrite_render_plan(o, mutate)
            with self.subTest(index=index):
                result, _, _ = self.run_case()
                self.assertFalse(result['passed'])

    def test_malformed_coverage_summary_is_not_accepted(self):
        def mutate(output):
            path = output / 'wholehouse_visibility_evidence.json'
            evidence = json.loads(path.read_text())
            evidence['passed'] = 'unknown'
            self.write(path, evidence)
        self.render_postmutation = mutate
        result, _, _ = self.run_case()
        self.assertFalse(result['passed'])

    def test_gpu_query_errors_never_launch_and_retain_failure_receipt(self):
        for index, error in enumerate((subprocess.TimeoutExpired(['nvidia-smi'], 1),
                subprocess.CalledProcessError(1, ['nvidia-smi']), FileNotFoundError('nvidia-smi'))):
            self.args.output = self.root / ('gpu-probe-failure-%d' % index)
            with patch.object(remote, 'require_linux_supervisor'), \
                    patch.object(remote.subprocess, 'run', side_effect=error), \
                    patch.object(remote, 'execute_command') as command:
                result = remote.run(self.args)
            self.assertFalse(result['passed'])
            command.assert_not_called()
            self.assertTrue((self.args.output / 'result.json').is_file())

    def test_duplicate_selected_uuid_and_process_nested_on_gpu_are_rejected(self):
        duplicate = gpu_xml().replace('</nvidia_smi_log>', '') + gpu_xml().split('<nvidia_smi_log>')[1]
        nested = gpu_xml().replace('</gpu>', '<mig><process_info><pid>42</pid></process_info></mig></gpu>')
        for index, xml in enumerate((duplicate, nested)):
            self.args.output = self.root / ('ambiguous-gpu-%d' % index)
            result, _, command = self.run_case(xml)
            self.assertFalse(result['passed'])
            command.assert_not_called()

    def test_unsupported_supervisor_never_queries_gpu(self):
        with patch.object(remote.sys, 'platform', 'unsupported'), \
                patch.object(remote.subprocess, 'run') as query, \
                patch.object(remote, 'execute_command') as command:
            result = remote.run(self.args)
        self.assertFalse(result['passed'])
        self.assertIn('Linux with /proc and pidfd support', result['error'])
        query.assert_not_called()
        command.assert_not_called()

    def test_render_exception_restores_environment_and_marks_failure(self):
        before = dict(os.environ)
        result, _, _ = self.run_case(launch=RuntimeError('fixture launch failed'))
        self.assertFalse(result['passed'])
        self.assertEqual(dict(os.environ), before)

    def test_coverage_failure_is_still_successful_complete_render(self):
        self.occluded = True
        result, _, _ = self.run_case()
        self.assertTrue(result['passed'], result)
        self.assertTrue(result['render_completed'])
        self.assertFalse(result['visibility_passed'])
        self.assertFalse(result['appearance_qualified'])

    def test_timeout_failed_cleanup_and_nonzero_process_exit_fail(self):
        for index, updates in enumerate((dict(timed_out=True), dict(cleanup_passed=False),
                                        dict(exit_code=1))):
            self.args.output = self.root / ('process-failure-%d' % index)
            self.process.update(updates)
            result, _, _ = self.run_case()
            self.assertFalse(result['passed'])
            self.process = dict(exit_code=0, timed_out=False, cleanup_passed=True,
                                cleanup=dict(complete=True), elapsed_s=.1)

    def test_existing_output_is_not_reused_or_modified(self):
        self.args.output.mkdir()
        sentinel = self.args.output / 'sentinel'
        sentinel.write_bytes(b'keep me')
        with self.assertRaises(FileExistsError):
            self.run_case()
        self.assertEqual(list(self.args.output.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b'keep me')

    def test_output_inside_source_is_rejected_without_writing(self):
        before = remote.snapshot(self.scene)
        self.args.output = self.scene / 'forbidden'
        with self.assertRaises(ValueError):
            self.run_case()
        self.assertEqual(remote.snapshot(self.scene), before)

    def test_cli_defaults_and_exit_code_follow_rendering_not_coverage(self):
        arguments = ['--scene', str(self.scene), '--output', str(self.args.output),
                     '--blender', str(self.blender), '--gpu-uuid', GPU]
        parsed = remote.parse_args(arguments)
        self.assertEqual(parsed.timeout_s, 900.)
        self.assertEqual(parsed.renderer, Path(remote.__file__).with_name('render_wholehouse.py'))
        with patch.object(remote, 'run', return_value=dict(passed=True, visibility_passed=False)), \
                patch('builtins.print'):
            self.assertEqual(remote.main(arguments), 0)
        with patch.object(remote, 'run', return_value=dict(passed=False)), patch('builtins.print'):
            self.assertEqual(remote.main(arguments), 1)


if __name__ == '__main__':
    unittest.main()
