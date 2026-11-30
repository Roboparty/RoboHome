import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = (Path(__file__).resolve().parents[1] / 'src')


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ArtifactRuntimeTests(unittest.TestCase):
    def test_two_cases_share_only_material_artifacts(self):
        from artifact_runtime import configure_artifact_reuse
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = []
            for name in ('first', 'second'):
                case = root / name
                runtime = dict(cache_root=str(case / 'cache'), usage_ledger=str(case / 'usage.json'),
                    joint_request=str(case / 'request.json'), out_root=str(case / 'generated'))
                configure_artifact_reuse(runtime, root / 'shared')
                cases.append(runtime)
            self.assertEqual(cases[0]['artifact_cache_root'], cases[1]['artifact_cache_root'])
            for key in ('usage_ledger', 'joint_request', 'cache_root', 'out_root'):
                self.assertNotEqual(cases[0][key], cases[1][key])

    def test_omission_keeps_existing_runtime_unchanged(self):
        from artifact_runtime import configure_artifact_reuse
        runtime = dict(cache_root='/case/cache')
        configure_artifact_reuse(runtime, None)
        self.assertEqual(runtime, dict(cache_root='/case/cache'))

    def test_native_adapter_consumes_cache_root_without_mutating_input(self):
        server = load_module('artifact_server', ROOT / 'engine/real_test/run_server_house.py')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = dict(cache_root=str(root / 'case/cache'),
                usage_ledger=str(root / 'case/usage.json'), artifact_cache_root=str(root / 'shared'))
            path = root / 'runtime.json'
            path.write_text(json.dumps(runtime))
            digest = server.digest(path)
            output = root / 'attempt'
            output.mkdir()
            result, receipt = server.prepare_native_runtime(path, runtime, output, digest)
            native = server.load(result)
            self.assertNotIn('artifact_cache_root', native)
            self.assertEqual(native['structural_material_cache_root'], str(root.resolve() / 'shared/material_catalog'))
            self.assertEqual(native['cache_root'], runtime['cache_root'])
            self.assertEqual(native['usage_ledger'], runtime['usage_ledger'])
            self.assertEqual(server.digest(path), digest)
            self.assertIn('artifact_cache_root', receipt['removed_adapter_keys'])

    def test_native_material_path_has_case_local_default(self):
        native = load_module('artifact_native_config', ROOT /
            'engine/source/scripts/internal/scene_generation/real_assets/runtime_configuration.py')
        self.assertEqual(native.material_catalog_cache_path(dict(cache_root='/case/cache')),
            Path('/case/cache/structural_materials'))
        self.assertEqual(native.material_catalog_cache_path(dict(cache_root='/case/cache',
            structural_material_cache_root='/shared/material_catalog')), Path('/shared/material_catalog'))
        self.assertIn('structural_material_cache_root', native.DEFAULTS)
        self.assertIn('structural_material_cache_root', native.PATH_KEYS)

    def test_shared_catalog_does_not_seed_case_retry_outside_case(self):
        server = load_module('artifact_server_seed', ROOT / 'engine/real_test/run_server_house.py')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = dict(cache_root=str(root / 'case/cache'), artifact_cache_root=str(root / 'shared'),
                same_case_material_cache=str(root / 'case/old/cache/structural_materials'),
                generation_case_root=str(root / 'case'))
            result = server.seed_runtime_material_cache(ROOT / 'engine/source', runtime)
            self.assertEqual(result['shared_material_cache'], str(root.resolve() / 'shared/material_catalog'))
            self.assertTrue(result['native_cache_validation_retained'])
            self.assertFalse((root / 'case/cache/structural_materials').exists())


if __name__ == '__main__':
    unittest.main()
