"""Fresh evidence contract, real subprocesses, and saved triangle geometry."""
import copy
import hashlib
import importlib
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest


PACKAGE = 'engine'
ASSET = 'a' * 64


def rectangle(x0=-1, y0=-1, x1=1, y1=1):
    return dict(type='Polygon', coordinates=[[
        [x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]])


WRITER = r'''
import hashlib, json, pathlib, sys, time
manifest, scene, output, source = map(pathlib.Path, sys.argv[1:5])
options = json.loads(sys.argv[5])
request = json.loads((output.parent / 'measurement_request.json').read_text())
print('measuring current fixture bytes', flush=True)
if options.get('sleep'): time.sleep(options['sleep'])
evidence = dict(schema='rhg.measured-refresh.v1',
    manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
    scene_sha256=hashlib.sha256(scene.read_bytes()).hexdigest(),
    task=dict(measured_supports=[dict(entity_id='table', surface=dict(
        height_m=.75, source_sha256='a'*64,
        region=dict(type='Polygon', coordinates=[[[-1,-1],[1,-1],[1,1],[-1,1],[-1,-1]]])),
        approach_clearance_width_m=.9, approach_source_sha256='a'*64)]),
    priors=dict(surfaces=[dict(entity_id='table', bounds_xy_m=[-1,-1,1,1],
                              source_sha256='a'*64)]))
for section in ('task', 'priors'):
    if section not in request: evidence.pop(section)
if options.get('stale_manifest'): evidence['manifest_sha256']='0'*64
if options.get('stale_scene'): evidence['scene_sha256']='0'*64
if options.get('mutate_scene'): scene.write_bytes(b'changed saved scene')
if options.get('mutate_manifest'): manifest.write_text(manifest.read_text()+' ')
if options.get('protected_task'):
    key, value = options['protected_task']
    evidence['task'][key] = value
if options.get('protected_priors'):
    key, value = options['protected_priors']
    evidence['priors'][key] = value
if options.get('anchor'):
    evidence['task']['measured_supports'][0]['surface']['xy_m'] = [.5,.5]
if options.get('nonfinite'):
    evidence['task']['measured_supports'][0]['surface']['height_m'] = float('nan')
if options.get('bad_width'):
    evidence['task']['measured_supports'][0]['approach_clearance_width_m'] = True
if options.get('wrong_source'):
    evidence['priors']['surfaces'][0]['source_sha256']='b'*64
if options.get('partial'):
    evidence['task']['measured_supports'][0].pop('approach_clearance_width_m')
    evidence['task']['measured_supports'][0].pop('approach_source_sha256')
    evidence['status']='pending'
if options.get('omit_task'): evidence.pop('task')
if options.get('no_output'): raise SystemExit(0)
if options.get('duplicate'):
    evidence['task']['measured_supports'] *= 2
output.write_text(json.dumps(evidence))
if options.get('mutate_script'):
    script = pathlib.Path(options['mutate_script'])
    script.write_text(script.read_text()+'\n# changed runner\n')
if options.get('retarget_script'):
    link, target = map(pathlib.Path, options['retarget_script'])
    link.unlink()
    link.symlink_to(target)
if options.get('exit'): raise SystemExit(options['exit'])
'''


class MeasurementRefreshTests(unittest.TestCase):
    def setUp(self):
        try:
            self.module = importlib.import_module(PACKAGE + '.measurement_refresh')
        except ModuleNotFoundError as error:
            if error.name != PACKAGE + '.measurement_refresh':
                raise
            self.fail('Fresh measurement hook is not implemented')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.manifest = self.root / 'generated.json'
        self.manifest.write_text(json.dumps(dict(scene_id='saved_house', entities=[
            dict(entity_id='table', asset_sha256=ASSET, dimensions_m=[2, 2, .75])])) + '\n')
        self.scene = self.root / 'saved_house.blend'
        self.scene.write_bytes(b'fixture scene bytes, never Blender evidence')
        self.config = dict(task=dict(support_entity_ids=['table'],
            target_dimensions_m=[.4, .3, .2], support_height_range_m=[.5, .95],
            minimum_approach_width_m=.8, measured_supports=[dict(entity_id='table',
                source_asset_id='retained', surface=dict(xy_m=[0, 0], height_m=.6,
                    region=rectangle(-.5, -.5, .5, .5)), approach_clearance_width_m=.1)]),
            priors=dict(surfaces=[dict(entity_id='table', bounds_xy_m=[-.5,-.5,.5,.5],
                source_sha256=ASSET)], reservations=[dict(support_entity_id='table',
                bounds_xy_m=[-.2,-.2,.2,.2], purpose='retain target')],
                motifs=[dict(motif_id='retain', entity_ids=['table'], source_sha256=ASSET,
                    relative_preferences=dict(near='window'))]))
        self.runner()

    def runner(self, **options):
        self.config['measurement_refresh'] = dict(command=[sys.executable, '-c', WRITER,
            '{manifest}', '{scene}', '{output}', '{source_root}', json.dumps(options)])

    def refresh(self, **kwargs):
        return self.module.refresh_measurements(self.config, self.manifest,
            self.root / 'refresh', source_root=self.root, timeout_s=kwargs.get('timeout_s', 5))

    def test_real_command_merges_only_measurements_and_retains_audit(self):
        original = copy.deepcopy(self.config)
        result = self.refresh()
        self.assertTrue(result['passed'], result)
        self.assertEqual(result['status'], 'refreshed')
        self.assertEqual(result['task']['target_dimensions_m'], [.4,.3,.2])
        row = result['task']['measured_supports'][0]
        self.assertEqual(row['surface']['xy_m'], [0,0])
        self.assertEqual(row['surface']['height_m'], .75)
        self.assertEqual(row['source_asset_id'], 'retained')
        self.assertEqual(result['priors']['reservations'], self.config['priors']['reservations'])
        self.assertEqual(result['priors']['motifs'], self.config['priors']['motifs'])
        self.assertEqual(result['evidence_manifest_sha256'],
                         hashlib.sha256(self.manifest.read_bytes()).hexdigest())
        self.assertEqual(result['input_sha256'][str(self.scene)],
                         hashlib.sha256(self.scene.read_bytes()).hexdigest())
        self.assertTrue(Path(result['receipt_path']).is_file())
        self.assertTrue(result['artifact_sha256'])
        self.assertFalse(result['physical_qualified'])
        self.assertFalse(result['whole_task_acceptance'])
        self.assertEqual(self.config, original)

    def test_no_runner_is_pending_and_does_not_reuse_old_evidence(self):
        self.config.pop('measurement_refresh')
        result = self.refresh()
        self.assertEqual(result['status'], 'pending', result)
        self.assertFalse(result['passed'])
        self.assertIsNone(result['evidence_manifest_sha256'])

    def test_stale_manifest_and_scene_are_failures(self):
        for option in ('stale_manifest', 'stale_scene'):
            with self.subTest(option=option), tempfile.TemporaryDirectory() as unused:
                self.runner(**{option: True})
                result = self.module.refresh_measurements(self.config, self.manifest,
                    Path(unused) / 'refresh', source_root=self.root, timeout_s=5)
                self.assertEqual(result['status'], 'failed', result)
                self.assertFalse(result['passed'])
                self.assertIsNone(result['evidence_manifest_sha256'])

    def test_missing_saved_scene_fails_before_launch(self):
        self.scene.unlink()
        result = self.refresh()
        self.assertEqual(result['status'], 'failed', result)
        self.assertIsNone(result['receipt_path'])

    def test_protected_task_requirements_cannot_be_replaced(self):
        for key, value in (('target_dimensions_m', [.01,.01,.01]),
                           ('minimum_approach_width_m', 0),
                           ('support_entity_ids', []), ('support_height_range_m', [0,10])):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as unused:
                self.runner(protected_task=[key, value])
                result = self.module.refresh_measurements(self.config, self.manifest,
                    Path(unused) / 'out', source_root=self.root, timeout_s=5)
                self.assertEqual(result['status'], 'failed', result)

    def test_reservations_motifs_and_anchor_cannot_change(self):
        for options in (dict(protected_priors=['reservations', []]),
                        dict(protected_priors=['motifs', []]), dict(anchor=True)):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as unused:
                self.runner(**options)
                result = self.module.refresh_measurements(self.config, self.manifest,
                    Path(unused) / 'out', source_root=self.root, timeout_s=5)
                self.assertEqual(result['status'], 'failed', result)

    def test_partial_output_is_pending_and_clears_stale_width(self):
        self.runner(partial=True)
        result = self.refresh()
        self.assertEqual(result['status'], 'pending', result)
        self.assertFalse(result['passed'])
        self.assertNotIn('approach_clearance_width_m', result['task']['measured_supports'][0])

    def test_missing_section_cannot_reuse_previous_surface(self):
        self.runner(omit_task=True)
        result = self.refresh()
        self.assertEqual(result['status'], 'pending', result)
        self.assertNotIn('region', result['task']['measured_supports'][0]['surface'])

    def test_invalid_evidence_is_failed(self):
        for option in ('nonfinite', 'bad_width', 'wrong_source', 'duplicate', 'no_output'):
            with self.subTest(option=option), tempfile.TemporaryDirectory() as unused:
                self.runner(**{option: True})
                result = self.module.refresh_measurements(self.config, self.manifest,
                    Path(unused) / 'out', source_root=self.root, timeout_s=5)
                self.assertEqual(result['status'], 'failed', result)

    def test_mutated_input_fails_and_retains_process_receipt(self):
        self.runner(mutate_scene=True)
        result = self.refresh()
        self.assertEqual(result['status'], 'failed', result)
        self.assertFalse(result['inputs_unchanged'])
        self.assertTrue(Path(result['receipt_path']).is_file())

    def test_process_failure_cannot_publish_valid_looking_evidence(self):
        self.runner(exit=7)
        result = self.refresh()
        self.assertEqual(result['status'], 'failed', result)
        self.assertFalse(result['passed'])

    def test_timeout_is_bounded_and_retained(self):
        self.runner(sleep=3)
        self.config['measurement_refresh']['timeout_s'] = .1
        result = self.refresh(timeout_s=1)
        self.assertEqual(result['status'], 'failed', result)
        receipt = json.loads(Path(result['receipt_path']).read_text())
        self.assertTrue(receipt['timed_out'])
        self.assertLess(receipt['elapsed_s'], 2.5)

    def test_only_originally_requested_sections_are_returned(self):
        self.config.pop('priors')
        result = self.refresh()
        self.assertTrue(result['passed'], result)
        self.assertNotIn('priors', result)

    def test_explicit_scene_output_is_relative_to_generated_manifest(self):
        self.scene.rename(self.root / 'scene.blend')
        self.config['generation'] = dict(scene_output='scene.blend')
        result = self.refresh()
        self.assertTrue(result['passed'], result)

    def test_motif_only_priors_preserve_metadata_without_surfaces(self):
        self.config.pop('task')
        self.config['priors'].pop('surfaces')
        self.config['priors'].pop('reservations')
        # A motif-only command emits no measured data, just the exact file pins.
        command = "import json,pathlib,hashlib,sys; m,s,o=map(pathlib.Path,sys.argv[1:]); o.write_text(json.dumps(dict(schema='rhg.measured-refresh.v1',manifest_sha256=hashlib.sha256(m.read_bytes()).hexdigest(),scene_sha256=hashlib.sha256(s.read_bytes()).hexdigest(),priors={})))"
        self.config['measurement_refresh']['command'] = [sys.executable, '-c', command,
                                                       '{manifest}', '{scene}', '{output}']
        result = self.refresh()
        self.assertTrue(result['passed'], result)
        self.assertEqual(result['priors'], self.config['priors'])
        self.assertNotIn('task', result)
        self.assertNotIn('surfaces', result['priors'])

    def test_runner_script_and_executable_are_bound_before_execution(self):
        script = self.root / 'runner.py'
        script.write_text(WRITER)
        options = dict(mutate_script=str(script))
        self.config['measurement_refresh']['command'] = [sys.executable, str(script),
            '{manifest}', '{scene}', '{output}', '{source_root}', json.dumps(options)]
        before = hashlib.sha256(script.read_bytes()).hexdigest()
        result = self.refresh()
        self.assertEqual(result['status'], 'failed', result)
        self.assertFalse(result['inputs_unchanged'])
        self.assertEqual(result['input_sha256'][str(script)], before)
        self.assertIn(str(Path(sys.executable).resolve()), result['input_sha256'])

    def test_requirements_token_points_to_retained_original_requirements(self):
        script = self.root / 'runner.py'
        script.write_text(WRITER + "\nassert pathlib.Path(sys.argv[6]).is_file()\n")
        self.config['measurement_refresh']['command'] = [sys.executable, str(script),
            '{manifest}', '{scene}', '{output}', '{source_root}', '{}', '{requirements}']
        result = self.refresh()
        self.assertTrue(result['passed'], result)
        request = json.loads((self.root / 'refresh/measurement_request.json').read_text())
        self.assertEqual(request['task'], self.config['task'])
        self.assertEqual(request['priors'], self.config['priors'])

    def test_stale_native_extra_input_hash_is_rejected(self):
        script = self.root / 'runner.py'
        script.write_text(WRITER + "\nevidence['input_sha256']={str(manifest):'0'*64}\noutput.write_text(json.dumps(evidence))\n")
        self.config['measurement_refresh']['command'] = [sys.executable, str(script),
            '{manifest}', '{scene}', '{output}', '{source_root}', '{}']
        result = self.refresh()
        self.assertEqual(result['status'], 'failed', result)

    def test_retargeting_explicit_runner_symlink_is_detected(self):
        original, replacement, link = (self.root / name for name in
                                       ('original.py', 'replacement.py', 'runner.py'))
        original.write_text(WRITER)
        replacement.write_text(WRITER + '\n# replacement\n')
        link.symlink_to(original)
        options = dict(retarget_script=[str(link), str(replacement)])
        self.config['measurement_refresh']['command'] = [sys.executable, str(link),
            '{manifest}', '{scene}', '{output}', '{source_root}', json.dumps(options)]
        result = self.refresh()
        self.assertEqual(result['status'], 'failed', result)
        self.assertFalse(result['inputs_unchanged'])


class SavedTriangleTests(unittest.TestCase):
    def measurer(self):
        try:
            return importlib.import_module(PACKAGE + '.real_test.measure_saved_scene')
        except ModuleNotFoundError as error:
            if error.name != PACKAGE + '.real_test.measure_saved_scene':
                raise
            self.fail('Saved-scene measurement CLI is not implemented')

    def test_triangle_union_preserves_a_hole_and_rejects_target_over_it(self):
        triangles = []
        for x0,y0,x1,y1 in ((-1,-1,1,-.25), (-1,.25,1,1),
                             (-1,-.25,-.25,.25), (.25,-.25,1,.25)):
            a,b,c,d = ([x0,y0,.75], [x1,y0,.75], [x1,y1,.75], [x0,y1,.75])
            triangles.extend([[a,b,c], [a,c,d]])
        measured = self.measurer().measure_triangle_surface(triangles)
        task = dict(support_entity_ids=['table'], target_dimensions_m=[.1,.1,.1],
                    measured_supports=[dict(entity_id='table', surface=dict(
                        measured, xy_m=[0,0]))])
        evaluate = importlib.import_module(PACKAGE + '.task_precheck').evaluate_task
        result = evaluate(dict(entities=[dict(entity_id='table')]), task)
        self.assertEqual(result['status'], 'geometry_rejected', result)
        self.assertEqual(len(measured['region']['coordinates']), 2)

    def test_sloped_and_nonfinite_triangles_cannot_supply_flat_support(self):
        module = self.measurer()
        for triangles in ([[[0,0,0], [1,0,0], [0,1,1]]],
                          [[[0,0,0], [1,0,0], [0,1,math.inf]]]):
            with self.subTest(triangles=triangles), self.assertRaises(ValueError):
                module.measure_triangle_surface(triangles)

    def test_prior_rectangle_is_inside_triangle_union_including_holes(self):
        module = self.measurer()
        from shapely.geometry import shape, box
        region = rectangle()
        region['coordinates'].append([[-.25,-.25],[-.25,.25],[.25,.25],[.25,-.25],[-.25,-.25]])
        bounds = module.measured_rectangle(region)
        self.assertTrue(shape(region).covers(box(*bounds)))


if __name__ == '__main__':
    unittest.main()
