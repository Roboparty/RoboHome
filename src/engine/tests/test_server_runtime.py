"""Server launcher boundaries and unmodified native material cache validation."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def launcher():
    path = ROOT / 'real_test/run_server_house.py'
    if not path.is_file():
        raise AssertionError('The server-native launcher has not been implemented')
    spec = importlib.util.spec_from_file_location('server_launcher', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ServerRuntimeTests(unittest.TestCase):
    def test_prepared_pool_without_its_native_receipt_is_not_ready(self):
        path = ROOT / 'real_test/prepare_server_runtime.py'
        spec = importlib.util.spec_from_file_location('server_prepare_receipt', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        import sqlite3
        with tempfile.TemporaryDirectory() as temporary:
            pool = Path(temporary) / 'prepared_assets.sqlite3'
            with sqlite3.connect(pool) as database:
                database.execute('create table candidates (candidate_json text)')
            self.assertFalse(module.check_sqlite(pool)['passed'])
            pool.with_suffix('.receipt.json').write_text(json.dumps(dict(
                schema='rhg.prepared_asset_pool.v2', sha256=module.digest(pool))))
            self.assertTrue(module.check_sqlite(pool)['passed'])
            pool.with_suffix('.receipt.json').write_text(json.dumps(dict(
                schema='rhg.prepared_asset_pool.v2', sha256='0' * 64)))
            self.assertFalse(module.check_sqlite(pool)['passed'])

    def test_native_argv_uses_fused_source_and_assembly_stop(self):
        module = launcher()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'source'
            commands = module.native_commands(source, root / 'runtime.json',
                root / 'request.json', root / 'generated')
        self.assertEqual(commands[0][-2:], ['--stop-after', 'assemble'])
        self.assertEqual(commands[0][2], str(source / 'scripts/run_mainline_pipeline.py'))
        self.assertEqual(commands[1][commands[1].index('--threads') + 1], '12')
        self.assertIn(str(source / 'scripts/internal/scene_generation/real_assets/verify_saved_blend.py'), commands[1])
        self.assertIn(str(source / 'scripts/internal/scene_generation/real_assets/verify_metric_layout.py'), commands[2])
        self.assertIn(str(source / 'scripts/internal/scene_generation/real_assets/verify_scene_geometry.py'), commands[3])

    def test_native_environment_excludes_supervisor_binary_modules(self):
        module = launcher()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            environment = module.runtime_environment(root, native=True)
            self.assertEqual(environment['PYTHONPATH'].split(':'),
                             [str(root / 'source'), str(root / 'inputs/native_site')])
            self.assertNotIn('supervisor_site', environment['PYTHONPATH'])
            for key in ('TMPDIR', 'TMP', 'TEMP', 'XDG_CACHE_HOME', 'CUDA_CACHE_PATH',
                        'PYTHONPYCACHEPREFIX', 'MPLCONFIGDIR'):
                self.assertTrue(Path(environment[key]).is_relative_to(root))
            self.assertEqual(environment['PYTHONNOUSERSITE'], '1')

    def test_material_catalog_tamper_is_rejected_before_copy(self):
        module = launcher()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, warm, cache = root / 'source', root / 'warm', root / 'cache'
            implementation = source / 'scripts/internal/scene_generation/real_assets/structural_material_selection.py'
            implementation.parent.mkdir(parents=True)
            implementation.write_text('original implementation')
            warm.mkdir()
            catalog = warm / 'structural_material_catalog_test.json'
            catalog.write_text('{}')
            receipt = dict(identity=dict(implementation_sha256=module.digest(implementation)),
                           catalog_path=str(catalog), catalog_sha256='0' * 64)
            (warm / 'structural_material_catalog_test.receipt.json').write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, 'cache bytes changed'):
                module.seed_material_cache(source, warm, cache)
            self.assertFalse(any(cache.rglob('*.json')))

    def test_exit75_is_accepted_only_with_cleanup_and_no_timeout(self):
        module = launcher()
        self.assertTrue(module.scope_passed(dict(exit_code=75, timed_out=False, cleanup_passed=True), (75,)))
        self.assertFalse(module.scope_passed(dict(exit_code=0, timed_out=False, cleanup_passed=True), (75,)))
        self.assertFalse(module.scope_passed(dict(exit_code=75, timed_out=True, cleanup_passed=True), (75,)))
        self.assertFalse(module.scope_passed(dict(exit_code=75, timed_out=False, cleanup_passed=False), (75,)))

    def test_server_config_keeps_default_geometry_and_bounded_repairs(self):
        path = ROOT / 'real_test/prepare_server_runtime.py'
        self.assertTrue(path.is_file(), 'Server dependency staging is not implemented')
        spec = importlib.util.spec_from_file_location('server_prepare', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'fusion'
            config = module.build_config(root)
            self.assertTrue(Path(config['generation']['runtime_template']).is_relative_to(root))
            self.assertTrue(config['repair_execution']['enabled'])
            self.assertEqual(config['repair_execution']['max_attempts'], 2)
            self.assertNotEqual(config.get('geometry_validation', {}).get('enabled'), False)
            self.assertIn('{source_root}', config['generation']['command'])
            self.assertIn('CUDA', config['wholehouse']['render']['command'])
            self.assertNotIn('OPTIX', config['wholehouse']['render']['command'])
            runtime = module.build_standalone_runtime(dict(seed=2026101805, rplan_index=4), root)
            self.assertEqual(runtime['usage_ledger'],
                             str(root / 'runtime/standalone_01/usage.json'))
            self.assertEqual(runtime['out_root'], str(root / 'runtime/standalone_01/generated'))

    def test_retry_runtime_isolates_all_mutable_state_from_failed_run_and_inputs(self):
        path = ROOT / 'real_test/prepare_server_runtime.py'
        spec = importlib.util.spec_from_file_location('server_prepare_retry', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(hasattr(module, 'build_retry_runtime'), 'Isolated native retry config is missing')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'fusion'
            runtime = module.build_retry_runtime(dict(seed=2026101805, rplan_index=4),
                root, 'server_native_02')
            for key in ('out_root', 'jobs_root', 'cache_root', 'usage_ledger', 'mdl_bake_cache',
                        'cuda_kernel_cache_root', 'baseline_root'):
                self.assertTrue(Path(runtime[key]).is_relative_to(root / 'runs/server_native_02'))
            self.assertEqual(runtime['seed'], 2026101805)
            self.assertEqual(runtime['rplan_index'], 4)


if __name__ == '__main__':
    unittest.main()
