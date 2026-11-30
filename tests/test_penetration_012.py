"""Task 012: independent penetration limits, lift probes and worker plumbing.

Real solid tests use manifold3d (including engine/vendor when available).
Configuration and subprocess argument tests run even without native geometry.
"""
import copy
import gzip
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from engine import geometry_validation as geometry
import task_scene_pipeline


class PenetrationSettingsTests(unittest.TestCase):
    def test_accepts_independent_penetration_limit(self):
        for tolerance in (1e-9, .001, .005):
            with self.subTest(tolerance=tolerance):
                options = dict(contact_tolerance_m=1e-5,
                               penetration_tolerance_m=tolerance)
                self.assertEqual(geometry.settings({'geometry_validation': options}), options)

    def test_rejects_invalid_penetration_limits(self):
        for value in (0, -1e-5, .005001, 10**400, float('inf'), float('nan'), True, '0.001', None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, 'penetration_tolerance_m'):
                    geometry.settings({'geometry_validation': {'penetration_tolerance_m': value}})

    def test_contact_limit_is_unchanged(self):
        with self.assertRaisesRegex(ValueError, 'contact_tolerance_m'):
            geometry.settings({'geometry_validation': dict(
                contact_tolerance_m=.001, penetration_tolerance_m=.001)})
        self.assertEqual(geometry.settings({'geometry_validation': {}}), {})

    def prepare_options(self, environment):
        helper = getattr(task_scene_pipeline, 'geometry_validation_settings', None)
        self.assertTrue(callable(helper), 'prepare must persist geometry validation options')
        return helper({'blender': '/test/blender'}, environment)

    def test_prepare_persists_environment_as_numeric_config(self):
        options = self.prepare_options({'RHG_PENETRATION_TOLERANCE_M': '0.001'})
        self.assertEqual(options, dict(enabled=True, blender='/test/blender', timeout_s=
                                       task_scene_pipeline.SUBPROCESS_TIMEOUT_DEFAULTS['RHG_GEOMETRY_VALIDATION_TIMEOUT_S'],
                                       penetration_tolerance_m=.001))
        with patch.dict(os.environ, {'RHG_PENETRATION_TOLERANCE_M': '.002'}, clear=True):
            self.assertEqual(task_scene_pipeline.geometry_validation_settings(
                {'blender': '/test/blender'})['penetration_tolerance_m'], .002)

    def test_prepare_omits_unset_penetration_limit(self):
        self.assertEqual(self.prepare_options({}),
                         dict(enabled=True, blender='/test/blender', timeout_s=
                              task_scene_pipeline.SUBPROCESS_TIMEOUT_DEFAULTS['RHG_GEOMETRY_VALIDATION_TIMEOUT_S']))

    def test_prepare_rejects_invalid_environment(self):
        for value in ('', 'invalid', '0', '-1', '.006', 'nan', 'inf'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.prepare_options({'RHG_PENETRATION_TOLERANCE_M': value})


class PenetrationWorkerTests(unittest.TestCase):
    def test_worker_command_passes_config_without_environment(self):
        from engine import process_control
        for options, expected in (({}, 1e-5), ({'contact_tolerance_m': 5e-5}, 5e-5),
                                  ({'penetration_tolerance_m': .001}, .001)):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as directory:
                output = Path(directory)

                def execute(command, cwd, log, timeout):
                    self.assertIn('--penetration-tolerance-m', command)
                    self.assertEqual(float(command[command.index('--penetration-tolerance-m')+1]),
                                     expected)
                    self.assertEqual(float(command[command.index('--contact-tolerance-m')+1]),
                                     options.get('contact_tolerance_m', 1e-5))
                    (output / 'solid_audit.json').write_text(json.dumps(dict(
                        complete=True, geometry_passed=True,
                        worker_identity=geometry.implementation_identity())))
                    return dict(exit_code=0, timed_out=False, cleanup_passed=True)

                with patch.dict(os.environ, {}, clear=True), patch.object(
                        process_control, 'execute_command', side_effect=execute):
                    geometry._audit_in_worker('manifest.json', 'meshes.json.gz', options, output, 30)

    def test_worker_cli_passes_both_limits_to_audit(self):
        for extra, expected in (([], 5e-5), (['--penetration-tolerance-m', '.001'], .001)):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                manifest, meshes, output = (root / n for n in ('manifest.json', 'meshes.gz', 'out.json'))
                manifest.write_text('{}')
                with gzip.open(meshes, 'wt') as stream:
                    json.dump({}, stream)
                command = ['geometry_validation.py', '--audit-worker', '--manifest', str(manifest),
                           '--meshes', str(meshes), '--output', str(output),
                           '--contact-tolerance-m', '0.00005'] + extra
                with patch.object(sys, 'argv', command), patch.object(
                        geometry, 'audit_meshes', return_value={'provenance': {}}) as audit:
                    geometry._worker_main()
                options = audit.call_args.args[2]
                self.assertEqual(options['contact_tolerance_m'], 5e-5)
                self.assertEqual(options.get('penetration_tolerance_m',
                                             options['contact_tolerance_m']), expected)


class RealPenetrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dependency_error = None
        try:
            cls.backend = geometry.solid_backend()
            import numpy
            import shapely
        except (ImportError, OSError) as exc:
            cls.dependency_error = ('Native geometry dependencies unavailable '
                                    '(also tried engine/vendor): ' + str(exc))
            return
        from engine.tests.test_geometry_validation import entity
        cls.entity = staticmethod(entity)

    def setUp(self):
        if self.dependency_error:
            self.skipTest(self.dependency_error)

    def cube(self, size=(1., 1., 1.), offset=(0., 0., 0.)):
        return self.backend.Manifold.cube(size).translate(offset)

    def audit(self, solids, options=None, parents=None):
        rows, meshes = [], []
        for identifier, solid in solids:
            mesh = solid.to_mesh64()
            vertices = mesh.vert_properties[:, :3]
            shell = identifier.startswith('shell:')
            meshes.append(dict(name=identifier[6:] if shell else identifier,
                               entity_id=None if shell else identifier,
                               vertices=vertices.tolist(), triangles=mesh.tri_verts.tolist()))
            if not shell:
                rows.append(self.entity(identifier, vertices.min(axis=0).tolist(),
                                        vertices.max(axis=0).tolist(), (parents or {}).get(identifier)))
        manifest, payload = {'entities': rows}, dict(world_vertices=True, meshes=meshes)
        before = copy.deepcopy((manifest, payload))
        result = geometry.audit_meshes(manifest, payload, options or {})
        self.assertEqual((manifest, payload), before)
        return result

    @staticmethod
    def pair(result, left='lower', right='upper'):
        return next(row for row in result['pair_checks'] if {row['left'], row['right']} == {left, right})

    @staticmethod
    def original_measurement(left, right):
        overlap = left ^ right
        volume = overlap.volume()
        depth = 2 * volume / overlap.surface_area() if volume > 1e-15 else 0.
        return volume, depth

    def stack(self, penetration):
        return [('shell:floor', self.cube((4., 4., .2), (-1., -1., -.2))),
                ('lower', self.cube()), ('upper', self.cube(offset=(0., 0., 1.-penetration)))]

    def test_exact_coplanar_cubes(self):
        solids = self.stack(0.)
        volume, depth = self.original_measurement(solids[1][1], solids[2][1])
        result = self.audit(solids, parents={'upper': 'lower'})
        check = self.pair(result)
        self.assertTrue(check['passed'], check)
        self.assertTrue(result['geometry_passed'], result)
        print('\nCoplanar baseline: volume=%g depth=%g original_passed=%s method=%s' %
              (volume, depth, depth <= 1e-5, check['method']))

    def test_two_mm_penetration_still_fails_after_one_um_lift(self):
        solids = self.stack(.002)
        volume, depth = self.original_measurement(solids[1][1], solids[2][1])
        _, lifted_depth = self.original_measurement(solids[1][1], solids[2][1].translate((0., 0., 1e-6)))
        self.assertGreater(lifted_depth, .001)
        result = self.audit(solids, {'penetration_tolerance_m': .001})
        control = self.audit(solids, {'penetration_tolerance_m': .005})
        self.assertEqual(result['contact_checks'], control['contact_checks'])
        check = self.pair(result)
        self.assertFalse(check['passed'], check)
        self.assertEqual(check['penetration_tolerance_m'], .001)
        self.assertAlmostEqual(check['overlap_volume_m3'], volume)
        self.assertAlmostEqual(check['overlap_equivalent_depth_m'], depth)
        self.assertEqual(check['method'], 'manifold3d_solid_intersection')
        self.assertNotIn('lift_probe_m', check)

    def test_half_mm_penetration_passes_one_mm_limit(self):
        check = self.pair(self.audit(self.stack(.0005), {'penetration_tolerance_m': .001}))
        self.assertTrue(check['passed'], check)
        self.assertLess(check['overlap_equivalent_depth_m'], .001)
        self.assertEqual(check['penetration_tolerance_m'], .001)
        self.assertNotIn('lift_probe_m', check)

    def test_unset_penetration_matches_original_decision(self):
        for options in ({}, {'contact_tolerance_m': 5e-5}):
            for penetration in (0., 1e-6, .0005, .002):
                with self.subTest(options=options, penetration=penetration):
                    solids = self.stack(penetration)
                    _, depth = self.original_measurement(solids[1][1], solids[2][1])
                    check = self.pair(self.audit(solids, options))
                    tolerance = options.get('contact_tolerance_m', 1e-5)
                    self.assertEqual(check['passed'], depth <= tolerance)
                    self.assertEqual(check['penetration_tolerance_m'], tolerance)

    def test_successful_probe_lifts_higher_bbox_in_either_pair_order(self):
        for tolerance in (1e-6, .001):
            delta = min(1e-6, tolerance/10)
            depth = tolerance + delta/2
            penetration = depth/(1-2*depth)  # 2V/S for a unit-area slab.
            for reverse in (False, True):
                with self.subTest(tolerance=tolerance, reverse=reverse):
                    solids = self.stack(penetration)
                    if reverse:
                        solids[1:] = reversed(solids[1:])
                    result = self.audit(solids, {'penetration_tolerance_m': tolerance})
                    control = self.audit(solids, {'penetration_tolerance_m': .005})
                    self.assertEqual(result['contact_checks'], control['contact_checks'])
                    check = self.pair(result)
                    self.assertTrue(check['passed'], check)
                    self.assertEqual(check['method'], 'manifold3d_solid_intersection_lift_probe')
                    self.assertEqual(check['lift_probe_m'], delta)
                    self.assertEqual(check['lift_probe_entity_id'], 'upper')
                    self.assertGreater(check['overlap_equivalent_depth_m'], tolerance)
                    self.assertLessEqual(check['lift_probe_overlap_equivalent_depth_m'], tolerance)
                    self.assertLess(check['lift_probe_overlap_volume_m3'], check['overlap_volume_m3'])

    def test_shell_pair_always_lifts_entity_even_with_lower_bbox_bottom(self):
        tolerance, delta = .001, 1e-6
        depth = tolerance + delta/2
        thickness = depth/(1-2*depth)
        shell = self.cube(offset=(0., 0., 1.))
        # A foot outside the shell makes the entity bbox bottom lower than the shell.
        body = self.cube(offset=(0., 0., 2.-thickness))
        foot = self.cube((.1, .1, .1), (2., 0., 0.))
        check = self.pair(self.audit([('object', body + foot), ('shell:shelf', shell)],
                                    {'penetration_tolerance_m': tolerance}), 'object', 'shell:shelf')
        self.assertTrue(check['passed'], check)
        self.assertEqual(check['lift_probe_entity_id'], 'object')
        self.assertEqual(check['lift_probe_m'], delta)

    def test_probe_accepts_volume_at_numerical_zero_cutoff(self):
        size, penetration, tolerance = 1e-4, 1.005e-7, 1e-8
        lower = self.cube((size, size, size))
        upper = self.cube((size, size, size), (0., 0., size-penetration))
        check = self.pair(self.audit([('lower', lower), ('upper', upper)],
                                    {'penetration_tolerance_m': tolerance}))
        self.assertTrue(check['passed'], check)
        self.assertGreater(check['overlap_volume_m3'], 1e-15)
        self.assertGreater(check['overlap_equivalent_depth_m'], tolerance)
        self.assertEqual(check['method'], 'manifold3d_solid_intersection_lift_probe')
        self.assertLessEqual(check['lift_probe_overlap_volume_m3'], 1e-15)
        self.assertEqual(check['lift_probe_overlap_equivalent_depth_m'], 0.)

    def test_larger_penetration_limit_does_not_relax_support_gap(self):
        solids = self.stack(-.0005)
        baseline = self.audit(solids, parents={'upper': 'lower'})
        relaxed = self.audit(solids, {'penetration_tolerance_m': .001}, parents={'upper': 'lower'})
        self.assertEqual(baseline['contact_checks'], relaxed['contact_checks'])
        contact = next(row for row in relaxed['contact_checks'] if row['entity_id'] == 'upper')
        self.assertFalse(contact['passed'])
        self.assertEqual(relaxed['contact_tolerance_m'], 1e-5)


class PenetrationConfigPropagationTests(unittest.TestCase):
    def geometry_options(self):
        options = task_scene_pipeline.geometry_validation_settings(
            {'blender': '/fixture/blender'}, {'RHG_PENETRATION_TOLERANCE_M': '.001'})
        options['contact_tolerance_m'] = 4e-5
        return options

    def test_saved_geometry_options_survive_two_retry_cases_without_environment(self):
        from types import ModuleType
        import layout_recovery

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            options = self.geometry_options()
            request = {'entities': [], 'furniture': []}
            selection = dict(passed=True, case_id='fixture',
                             request_fingerprint='request', fulfillment={})
            for name in ('desired_scene_spec.json', 'runtime-prep.json', 'robot_task_intent.json',
                         'deferred_requirements.json', 'input_provenance.json'):
                layout_recovery.save(root / name, {})
            layout_recovery.save(root / 'source_request.json', request)
            layout_recovery.save(root / 'runtime.json', {'seed': 7, 'retrieval_index': 'unused'})
            layout_recovery.save(root / 'dynamic_selection.json', selection)
            layout_recovery.save(root / 'furnishing_fulfillment.json', {})
            layout_recovery.save(root / 'chain_config.json', dict(
                geometry_validation=options,
                generation={'command': ['fixture', '--isolation', str(root)]}))
            original_config = (root / 'chain_config.json').read_bytes()

            def select(runtime, original, spec, next_case, **kwargs):
                layout_recovery.save(next_case / 'dynamic_selection.json', selection)
                layout_recovery.save(next_case / 'furnishing_fulfillment.json', {})
                return runtime, copy.deepcopy(original), copy.deepcopy(selection)

            shell = ModuleType('requested_shell')
            shell.project = lambda source, target, request: target
            helpers = (Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/real_assets'
            with patch.object(sys, 'path', [str(helpers), *sys.path]), \
                    patch.dict(sys.modules, {'requested_shell': shell}), \
                    patch.dict(os.environ, {}, clear=True), \
                    patch('dynamic_selection.prepare_dynamic_domains', side_effect=select), \
                    patch('furnishing_fulfillment.effective_scene_spec', return_value={}), \
                    patch('task_asset_selection.prepared_catalog', return_value=({}, {})), \
                    patch('style_candidate_pools.CandidatePoolSession.restore'), \
                    patch('selection_pipeline.optimize_selection',
                          return_value=(request, {'retrieval': {}})), \
                    patch.object(layout_recovery, 'copy_placeholder_evidence'), \
                    patch('furnishing_adapter.declare_shell_relations',
                          side_effect=lambda source, declared, request, runtime: copy.deepcopy(runtime)):
                previous = root
                for number in (2, 3):
                    next_case = root / ('attempt_%03d' % number)
                    layout_recovery._prepare_retry(root, previous, next_case,
                        {'status': 'retry_same_style_function_pool', 'fixed_entities': []},
                        {'attempt': str(previous / 'native_attempt')}, root / 'engine')
                    config = layout_recovery.read(next_case / 'chain_config.json')
                    self.assertNotIn('RHG_PENETRATION_TOLERANCE_M', os.environ)
                    self.assertEqual(config['geometry_validation'], options)
                    self.assertEqual(config['generation']['runtime_template'], str(next_case / 'runtime.json'))
                    self.assertEqual((root / 'chain_config.json').read_bytes(), original_config)
                    previous = next_case

    def test_wholehouse_and_chain_deliver_saved_options_to_validator(self):
        import importlib.util
        from types import ModuleType

        # Resolve canonical modules through sys.modules; a previous isolated
        # import can leave stale package attributes after patch.dict restores it.
        # Load dependencies before that restoration can evict them, so patches
        # target the same module instances as the real controller.
        # Only room planning is stubbed here; this test does not need Shapely.
        run_chain = importlib.import_module('engine.run_chain')
        validator_module = importlib.import_module('engine.geometry_validation')
        room_program = ModuleType('engine.room_program')
        room_program.compile_room_program = lambda *args, **kwargs: {}
        room_program.evaluate_room_program = lambda *args, **kwargs: dict(
            passed=True, issues=[], unknowns=[])
        source = (Path(__file__).resolve().parents[1] / 'src') / 'engine/wholehouse_pipeline.py'
        spec = importlib.util.spec_from_file_location('engine._penetration_pipeline_fixture', source)
        pipeline = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'engine.room_program': room_program}):
            spec.loader.exec_module(pipeline)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            options = self.geometry_options()
            manifest = dict(scene_id='synthetic_contract_only',
                floor_plan={'rooms': [{'room_id': 'living', 'room_type': 'living',
                                       'bounds_m': [0, 0, 5, 5]}], 'doors': []},
                entities=[dict(entity_id='sofa', role='sofa', room_id='living', asset_id='fixture',
                               center_xy_m=[2, 2], dimensions_m=[2, 1, 1], yaw_deg=0, base_z_m=0)])
            request = dict(schema='rhg.scene_request.v1', mode='pool',
                task_kind='scene_generation', task_text='Synthetic configuration fixture.',
                entities=copy.deepcopy(manifest['entities']),
                furniture=[dict(entity_id='sofa', candidate_asset_ids=['fixture'])])
            config = dict(schema='rhg.frontier-chain-config.v1', manifest='manifest.json',
                request='request.json', geometry_validation=options,
                generation=dict(command=['synthetic-copy-manifest',
                    '{manifest}', '{attempt_dir}/generated.json'],
                    manifest_output='generated.json', timeout_s=5))
            for name, value in (('manifest.json', manifest), ('request.json', request), ('config.json', config)):
                (root / name).write_text(json.dumps(value))
            original_config = (root / 'config.json').read_bytes()
            captured = []

            def generate(command, cwd, log_path, timeout):
                # A configuration fixture needs a generated manifest, not OS
                # process tracking/cleanup or an installed native generator.
                # Keep the real chain's command expansion and output checks.
                self.assertEqual(command, ['synthetic-copy-manifest',
                    str(root / 'manifest.json'),
                    str(root / 'output/chain/attempt_01/generated.json')])
                self.assertEqual(cwd, run_chain.BASE / 'source')
                self.assertEqual(timeout, 5)
                Path(command[2]).write_bytes(Path(command[1]).read_bytes())
                log_path.write_text('Synthetic configuration fixture; no native generation.\n')
                return dict(exit_code=0, timed_out=False, cleanup_passed=True,
                            cleanup={'complete': True})

            def validate(incoming, manifest_path, output, *, timeout_s):
                captured.append(copy.deepcopy(incoming))
                self.assertEqual(json.loads(manifest_path.read_text()), manifest)
                self.assertEqual(output, (root / 'output/chain/attempt_01/geometry').resolve())
                self.assertEqual(timeout_s, 5)
                # This test ends at the actual validator call, before any Blender work.
                raise ValueError('fixture_stopped_at_geometry_validator')

            # Release/source hashes are independent of configuration plumbing;
            # this fixture exercises the controllers, not release qualification.
            with patch.dict(os.environ, {}, clear=True), \
                    patch.object(run_chain, 'runtime_implementation_identity',
                          return_value={'scope': 'synthetic_configuration_fixture'}), \
                    patch.object(run_chain, 'base_identity',
                          return_value={'passed': True, 'files': 0, 'mismatches': []}), \
                    patch.object(run_chain, 'execute_command', side_effect=generate) as generator, \
                    patch.object(validator_module, 'validate_generated_scene', side_effect=validate) as validator:
                result = pipeline.run_wholehouse(root / 'config.json', root / 'output', execute=True)
            native = json.loads((root / 'output/chain/result.json').read_text()) if (
                root / 'output/chain/result.json').exists() else {}
            self.assertEqual(validator.call_count, 1, dict(result=result,
                native={key: native.get(key) for key in ('status', 'error', 'command')}))
            self.assertEqual(generator.call_count, 1, native)
            self.assertTrue(result['generation_executed'], result)
            self.assertEqual(captured[0]['geometry_validation'], options)
            effective = json.loads((root / 'output/effective_config.json').read_text())
            self.assertEqual(effective['geometry_validation'], options)
            self.assertTrue(native['native_contract_passed'], native)
            self.assertEqual(native['error'], 'fixture_stopped_at_geometry_validator')
            self.assertEqual((root / 'config.json').read_bytes(), original_config)

    def test_repair_absolute_config_preserves_independent_geometry_copy(self):
        from engine.repair_execution import _absolute_config

        original = dict(manifest='manifest.json', request='request.json',
                        geometry_validation=self.geometry_options())
        before = copy.deepcopy(original)
        absolute = _absolute_config(original, (Path(tempfile.gettempdir()) / 'penetration-config-fixture'))
        self.assertEqual(absolute['geometry_validation'], before['geometry_validation'])
        absolute['geometry_validation']['penetration_tolerance_m'] = .002
        self.assertEqual(original, before)


class RoomPairEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util
        from types import ModuleType

        # These evidence consumers use no polygons. Load their actual module
        # with import-only placeholders if Shapely is absent; never fake a check.
        stubs = {}
        try:
            import shapely
        except ImportError:
            def unused_geometry(*args, **kwargs):
                raise AssertionError('Evidence tests must not call polygon geometry')
            for name in ('shapely', 'shapely.affinity', 'shapely.errors', 'shapely.geometry'):
                stubs[name] = ModuleType(name)
            stubs['shapely.errors'].GEOSException = type('GEOSException', (Exception,), {})
            stubs['shapely.geometry'].Polygon = unused_geometry
            stubs['shapely.geometry'].box = unused_geometry
        source = (Path(__file__).resolve().parents[1] / 'src') / 'engine/room_program.py'
        spec = importlib.util.spec_from_file_location('engine._penetration_room_evidence', source)
        cls.room = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, stubs):
            spec.loader.exec_module(cls.room)

    def fixture(self, **changes):
        pair = dict(left='a', right='b', passed=True, complete=True, status='measured',
                    method='manifold3d_solid_intersection_lift_probe',
                    overlap_volume_m3=2e-6, overlap_equivalent_depth_m=.002,
                    penetration_tolerance_m=.001, lift_probe_m=1e-6,
                    lift_probe_overlap_volume_m3=1e-6,
                    lift_probe_overlap_equivalent_depth_m=.0005)
        pair.update(changes)
        entities = {eid: dict(entity_id=eid, world_bbox_m=[[x, 0., 0.], [x+1., 1., 1.]],
                             center_xy_m=[x+.5, .5], yaw_deg=0., base_z_m=0., dimensions_m=[1., 1., 1.])
                    for eid, x in (('a', 0.), ('b', .5))}
        evidence = dict(status='measured', complete=True, diagnostics=[],
                        collision_method='manifold3d_solid_intersection',
                        entity_readbacks=copy.deepcopy(entities),
                        entity_checks={eid: dict(solid_complete=True, collision_complete=True,
                                                collision_passed=True) for eid in entities},
                        pair_checks=[pair])
        return entities, evidence, pair

    def assert_consumers(self, expected, entities, evidence, pair):
        before = copy.deepcopy((entities, evidence))
        self.assertEqual(self.room._zero_or_tolerated_overlap(pair), expected, pair)
        self.assertEqual(self.room._exact_pair_clear('a', 'b', entities, evidence), expected, pair)
        self.assertEqual(self.room._skipped_support_collisions_clear(entities, evidence), expected, pair)
        self.assertEqual((entities, evidence), before)

    def test_consumers_accept_measured_lift_depth_and_zero_volume(self):
        for change in ({}, {'lift_probe_overlap_volume_m3': 0.,
                            'lift_probe_overlap_equivalent_depth_m': None},
                       {'lift_probe_overlap_volume_m3': 1e-15},
                       {'lift_probe_overlap_equivalent_depth_m': 0.},
                       {'lift_probe_overlap_equivalent_depth_m': .001},
                       {'lift_probe_m': .001/10},
                       {'penetration_tolerance_m': .005,
                        'lift_probe_overlap_equivalent_depth_m': .005}):
            with self.subTest(change=change):
                self.assert_consumers(True, *self.fixture(**change))
        entities, evidence, pair = self.fixture(lift_probe_overlap_volume_m3=0.)
        pair.pop('lift_probe_overlap_equivalent_depth_m')
        self.assert_consumers(True, entities, evidence, pair)

    def test_consumers_accept_regular_one_mm_limit(self):
        for tolerance in (.001, .005):
            with self.subTest(tolerance=tolerance):
                self.assert_consumers(True, *self.fixture(
                    method='manifold3d_solid_intersection',
                    penetration_tolerance_m=tolerance, overlap_equivalent_depth_m=.0005))

    def test_lift_requires_explicit_success_complete_and_measured_fields(self):
        for field, value in (('passed', False), ('passed', 1), ('complete', False),
                             ('complete', 1), ('status', 'pending')):
            with self.subTest(field=field, value=value):
                self.assert_consumers(False, *self.fixture(**{field: value}))
        for field in ('passed', 'complete', 'status', 'penetration_tolerance_m',
                      'lift_probe_m', 'lift_probe_overlap_volume_m3',
                      'lift_probe_overlap_equivalent_depth_m'):
            with self.subTest(missing=field):
                entities, evidence, pair = self.fixture()
                pair.pop(field)
                self.assert_consumers(False, entities, evidence, pair)

    def test_lift_rejects_invalid_probe_measurements_even_with_zero_original_overlap(self):
        mutations = [('lift_probe_overlap_volume_m3', value)
                     for value in (float('nan'), float('inf'), True, None)]
        mutations += [('lift_probe_overlap_equivalent_depth_m', value)
                      for value in (-1e-6, .001001, float('nan'), float('inf'), True, None)]
        mutations += [('lift_probe_m', value)
                      for value in (0., -1e-6, .000100001, float('nan'), float('inf'), True, None)]
        for original_volume in (0., 2e-6):
            for field, value in mutations:
                with self.subTest(original_volume=original_volume, field=field, value=value):
                    self.assert_consumers(False, *self.fixture(
                        overlap_volume_m3=original_volume, **{field: value}))

    def test_consumers_reject_out_of_range_penetration_limit(self):
        for method in ('manifold3d_solid_intersection', 'manifold3d_solid_intersection_lift_probe'):
            for tolerance in (0., -.001, .005001, float('nan'), float('inf'), True, 10**400):
                for volume in (0., 2e-6):
                    with self.subTest(method=method, tolerance=tolerance, volume=volume):
                        self.assert_consumers(False, *self.fixture(
                            method=method, penetration_tolerance_m=tolerance,
                            overlap_volume_m3=volume))

    def test_real_penetration_and_failed_pair_remain_rejected(self):
        self.assert_consumers(False, *self.fixture(method='manifold3d_solid_intersection'))
        entities, evidence, pair = self.fixture(method='manifold3d_solid_intersection',
                                               overlap_equivalent_depth_m=.0005, passed=False)
        self.assertFalse(self.room._exact_pair_clear('a', 'b', entities, evidence))
        self.assertFalse(self.room._skipped_support_collisions_clear(entities, evidence))

    def test_lift_cannot_clear_collision_diagnostics_duplicate_pairs_or_stale_readback(self):
        for case in ('collision', 'duplicate', 'readback', 'unknown_method'):
            with self.subTest(case=case):
                entities, evidence, pair = self.fixture()
                if case == 'collision':
                    evidence['diagnostics'] = [dict(code='collision', entity_ids=['a', 'b'])]
                elif case == 'duplicate':
                    evidence['pair_checks'].append(copy.deepcopy(pair))
                elif case == 'readback':
                    evidence['entity_readbacks']['a']['yaw_deg'] = 90.
                else:
                    pair['method'] = 'unknown_method'
                self.assertFalse(self.room._exact_pair_clear('a', 'b', entities, evidence))
                self.assertFalse(self.room._skipped_support_collisions_clear(entities, evidence))

    def test_legacy_zero_volume_and_aabb_proofs_remain_accepted(self):
        for volume in (0., -1e-15, 1e-15):
            self.assertTrue(self.room._zero_or_tolerated_overlap({'overlap_volume_m3': volume}))
        entities, evidence, pair = self.fixture(method='saved_mesh_aabb_separation', overlap_volume_m3=0.)
        for key in tuple(pair):
            if key.startswith('lift_probe') or key in ('penetration_tolerance_m', 'overlap_equivalent_depth_m'):
                pair.pop(key)
        self.assert_consumers(True, entities, evidence, pair)

    def test_contact_tolerance_upper_bound_remains_unchanged(self):
        entities, evidence, pair = self.fixture()
        entities['a']['supported_by_entity_id'] = 'b'
        evidence.update(contact_tolerance_m=1e-4, contact_checks=[dict(
            entity_id='a', support_entity_id='b', support_type='surface', passed=True,
            complete=True, status='measured', pending_fields=[],
            method='bottom_vertices_and_face_centroids', gaps_m=[0.], sample_count=1)])
        self.assertTrue(self.room._measured_support(entities['a'], 'b', entities, evidence))
        evidence['contact_tolerance_m'] = .001
        self.assertFalse(self.room._measured_support(entities['a'], 'b', entities, evidence))
        entities, evidence, pair, certificate = self._floor_cover_fixture()
        evidence['contact_tolerance_m'] = 1e-4
        self.assertIs(self.room._permitted_floor_cover_contact(
            'chair', 'cover', entities, evidence, pair), certificate)
        evidence['contact_tolerance_m'] = .001
        self.assertIsNone(self.room._permitted_floor_cover_contact(
            'chair', 'cover', entities, evidence, pair))

    def _floor_cover_fixture(self, method='manifold3d_solid_intersection_lift_probe'):
        from hashlib import sha256

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        entities = {}
        for identifier, role, low, high in (
                ('chair', 'cabinet', [2., 2., 0.], [3., 3., 1.]),
                ('cover', 'rug', [1., 1., 0.], [4., 4., .002])):
            entities[identifier] = dict(entity_id=identifier, asset_id='asset-' + identifier,
                room_id='room', role=role, world_bbox_m=[low, high],
                center_xy_m=[(low[i] + high[i]) / 2 for i in (0, 1)], yaw_deg=0.,
                base_z_m=low[2], dimensions_m=[high[i] - low[i] for i in range(3)])
        cover = entities['cover']
        cover.update(pool_candidate_key='measured-cover-record', asset_sha256='a' * 64,
            runtime_sha256='b' * 64,
            canonical_transform=[1., 0., 0., 0., 0., 1., 0., 0.,
                                 0., 0., 1., 0., 0., 0., 0., 1.])
        identity = {key: cover[key] for key in
                    ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_transform')}
        source = root / 'source_contact.json'
        source.write_text(json.dumps(dict(schema='rhg.layout_surface_feedback.v1',
            records={cover['pool_candidate_key']: dict(identity=identity)})))
        source_sha = sha256(source.read_bytes()).hexdigest()
        manifest_fingerprint = self.room._fingerprint({'entities': list(entities.values())})
        scene_sha, mesh_fingerprint = 'c' * 64, 'd' * 64
        pair = dict(left='chair', right='cover', method=method, passed=True,
                    complete=True, status='measured', overlap_volume_m3=.002,
                    permitted_contact=True)
        if method == 'manifold3d_solid_intersection_lift_probe':
            pair.update(penetration_tolerance_m=.001, overlap_equivalent_depth_m=.002,
                lift_probe_m=1e-6, lift_probe_entity_id='chair',
                lift_probe_overlap_volume_m3=2e-6,
                lift_probe_overlap_equivalent_depth_m=.0005)
        evidence = dict(status='measured', complete=True, geometry_passed=True,
            full_geometry_complete=True, full_geometry_passed=True, full_scope_qualified=True,
            pending_fields=[], full_pending_fields=[], diagnostics=[], skipped_checks=[],
            physical_qualified=False, whole_task_acceptance=False,
            scene_sha256=scene_sha, manifest_fingerprint=manifest_fingerprint,
            provenance=dict(scene_sha256=scene_sha, mesh_fingerprint=mesh_fingerprint),
            input_sha256={str(source): source_sha}, contact_tolerance_m=1e-5,
            entity_readbacks={eid: {key: copy.deepcopy(row[key]) for key in
                ('world_bbox_m', 'center_xy_m', 'yaw_deg', 'base_z_m', 'dimensions_m')}
                for eid, row in entities.items()},
            entity_checks={eid: {key: True for key in
                ('solid_complete', 'contact_complete', 'contact_passed',
                 'collision_complete', 'collision_passed', 'geometry_complete',
                 'geometry_passed', 'full_geometry_complete', 'full_geometry_passed')}
                for eid in entities},
            contact_checks=[dict(entity_id=eid, support_type='floor', support_entity_id=None,
                complete=True, passed=True, status='measured', pending_fields=[],
                method='bottom_vertices_and_face_centroids', sample_count=4,
                gaps_m=[0., 0., 0., 0.], flat_contact_region_checked=True,
                unsupported_area_m2=0., support_coverage=1.) for eid in entities],
            pair_checks=[pair])
        names = ['floor__room']
        certificate = dict(schema='rhg.permitted_floor_cover_contact.v1',
            policy_revision='thin-floor-cover-common-floor-v1',
            kind='thin_floor_cover_common_floor_contact', complete=True, passed=True,
            physical_qualified=False, entity_ids=['chair', 'cover'],
            floor_cover_entity_id='cover', furniture_entity_id='chair', room_id='room',
            overlap_volume_m3=.002, scene_sha256=scene_sha,
            manifest_fingerprint=manifest_fingerprint, mesh_fingerprint=mesh_fingerprint,
            source_evidence_path=str(source), source_evidence_sha256=source_sha,
            source_identity=identity, common_floor_z_m=0., common_floor_mesh_names=names,
            permitted_band_m=[0., .005], intersection_z_range_m=[0., .002],
            floor_support_proofs=[dict(entity_id=eid, support_type='floor',
                support_entity_id=None, complete=True, passed=True, actual_bottom_z_m=0.,
                common_floor_mesh_names=names,
                bottom_contact_geometry_proof=dict(
                    method='complete_saved_triangle_minimum_plane_points_edges_faces_covered',
                    complete=True, passed=True, actual_bottom_z_m=0.,
                    contact_geometry_kind='GeometryCollection', uncovered_geometry_empty=True,
                    common_floor_mesh_names=names)) for eid in entities])
        self._seal_floor_cover_fixture(evidence, pair, certificate)
        return entities, evidence, pair, certificate

    def _seal_floor_cover_fixture(self, evidence, pair, certificate):
        certificate.pop('certificate_id', None)
        certificate['certificate_id'] = self.room._fingerprint(certificate)
        evidence['permitted_floor_cover_contacts'] = [certificate]
        pair['permitted_contact_certificate_id'] = certificate['certificate_id']

    def test_floor_cover_certificate_accepts_valid_lift_probe(self):
        entities, evidence, pair, certificate = self._floor_cover_fixture()
        before = copy.deepcopy((entities, evidence, pair, certificate))
        self.assertIs(self.room._permitted_floor_cover_contact(
            'chair', 'cover', entities, evidence, pair), certificate)
        self.assertEqual((entities, evidence, pair, certificate), before)

    def test_floor_cover_certificate_cannot_override_failed_lift_or_invalid_tolerance(self):
        entities, evidence, pair, _ = self._floor_cover_fixture()
        changes = [dict(passed=False), dict(complete=False), dict(status='pending'),
            dict(lift_probe_overlap_equivalent_depth_m=.001001),
            dict(lift_probe_overlap_equivalent_depth_m=-1e-6),
            dict(lift_probe_overlap_equivalent_depth_m=float('nan')),
            dict(lift_probe_overlap_volume_m3=float('inf'))]
        changes.extend(dict(penetration_tolerance_m=value) for value in
                       (None, True, '0.001', 0., -.001, .005001, float('nan'),
                        float('inf'), 10**400))
        for change in changes:
            with self.subTest(change=change):
                invalid = dict(pair, **change)
                self.assertIsNone(self.room._permitted_floor_cover_contact(
                    'chair', 'cover', entities, evidence, invalid))
        for key in ('penetration_tolerance_m', 'lift_probe_overlap_volume_m3',
                    'lift_probe_overlap_equivalent_depth_m'):
            with self.subTest(missing=key):
                invalid = dict(pair)
                invalid.pop(key)
                self.assertIsNone(self.room._permitted_floor_cover_contact(
                    'chair', 'cover', entities, evidence, invalid))

    def test_floor_cover_certificate_stays_required_for_both_solid_methods(self):
        for method in ('manifold3d_solid_intersection',
                       'manifold3d_solid_intersection_lift_probe'):
            for corruption in ('missing', 'duplicate', 'bad_identifier', 'wrong_volume',
                               'wrong_mesh', 'incomplete_bottom_proof', 'changed_source_bytes',
                               'rehashed_wrong_source_schema'):
                with self.subTest(method=method, corruption=corruption):
                    entities, evidence, pair, certificate = self._floor_cover_fixture(method)
                    if corruption == 'missing':
                        evidence['permitted_floor_cover_contacts'] = []
                    elif corruption == 'duplicate':
                        evidence['permitted_floor_cover_contacts'].append(copy.deepcopy(certificate))
                    elif corruption == 'bad_identifier':
                        pair['permitted_contact_certificate_id'] = '0' * 64
                    elif corruption in ('wrong_volume', 'wrong_mesh', 'incomplete_bottom_proof'):
                        if corruption == 'wrong_volume':
                            certificate['overlap_volume_m3'] = .003
                        elif corruption == 'wrong_mesh':
                            certificate['mesh_fingerprint'] = 'e' * 64
                        else:
                            certificate['floor_support_proofs'][0][
                                'bottom_contact_geometry_proof']['complete'] = False
                        self._seal_floor_cover_fixture(evidence, pair, certificate)
                    elif corruption == 'changed_source_bytes':
                        source = Path(certificate['source_evidence_path'])
                        source.write_bytes(source.read_bytes() + b' ')
                    else:
                        from hashlib import sha256
                        source = Path(certificate['source_evidence_path'])
                        data = json.loads(source.read_text())
                        data['schema'] = 'source_annotation'
                        source.write_text(json.dumps(data))
                        digest = sha256(source.read_bytes()).hexdigest()
                        certificate['source_evidence_sha256'] = digest
                        evidence['input_sha256'][str(source)] = digest
                        self._seal_floor_cover_fixture(evidence, pair, certificate)
                    self.assertIsNone(self.room._permitted_floor_cover_contact(
                        'chair', 'cover', entities, evidence, pair))

    def test_floor_cover_legacy_solid_certificate_needs_no_probe_metadata(self):
        entities, evidence, pair, certificate = self._floor_cover_fixture(
            'manifold3d_solid_intersection')
        self.assertNotIn('penetration_tolerance_m', pair)
        self.assertNotIn('overlap_equivalent_depth_m', pair)
        self.assertFalse(any(key.startswith('lift_probe') for key in pair))
        self.assertIs(self.room._permitted_floor_cover_contact(
            'chair', 'cover', entities, evidence, pair), certificate)
        for tolerance in (.005001, .006, 0., -.001, True, float('nan'), float('inf')):
            with self.subTest(invalid_solid_tolerance=tolerance):
                invalid = dict(pair, penetration_tolerance_m=tolerance)
                self.assertIsNone(self.room._permitted_floor_cover_contact(
                    'chair', 'cover', entities, evidence, invalid))


if __name__ == '__main__':
    unittest.main(verbosity=2)
