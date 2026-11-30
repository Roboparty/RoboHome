"""Path portability and byte-for-byte data regression."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')


class PathResolutionTests(unittest.TestCase):
    def paths(self):
        self.assertIsNotNone(importlib.util.find_spec('rhg_paths'), 'implement rhg_paths')
        import rhg_paths
        return rhg_paths

    def test_expand_nested_values_and_sha_mapping_keys(self):
        paths = self.paths()
        source = {'${RHG_ASSET_AUDIT_ROOT}/a.glb': ['${RHG_LIBRARY_ROOT}/b', 3, None]}
        with patch.dict(os.environ, {'RHG_ASSET_AUDIT_ROOT': '/assets', 'RHG_LIBRARY_ROOT': '/lib'}, clear=True):
            self.assertEqual(paths.resolve(source), {'/assets/a.glb': ['/lib/b', 3, None]})
        self.assertIn('${RHG_ASSET_AUDIT_ROOT}/a.glb', source)

    def test_missing_variable_is_actionable_and_empty_is_missing(self):
        paths = self.paths()
        for env in ({}, {'RHG_ASSET_AUDIT_ROOT': ''}):
            with patch.dict(os.environ, env, clear=True):
                with self.assertRaisesRegex(ValueError, 'set RHG_ASSET_AUDIT_ROOT to'):
                    paths.resolve('${RHG_ASSET_AUDIT_ROOT}/repairs/a')

    def test_external_inputs_have_no_implicit_filesystem_defaults(self):
        paths = self.paths()
        with patch.dict(os.environ, {'RHG_PATHS_LEGACY_DEFAULTS': '1'}, clear=True):
            with self.assertRaisesRegex(ValueError, 'RHG_ASSET_AUDIT_ROOT'):
                paths.resolve('${RHG_ASSET_AUDIT_ROOT}/a')
            os.environ['RHG_ASSET_AUDIT_ROOT'] = 'configured-assets'
            self.assertEqual(paths.resolve('${RHG_ASSET_AUDIT_ROOT}/a'), 'configured-assets/a')

    def test_unknown_variable_does_not_silently_survive(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'set RHG_TEST_UNKNOWN to'):
                self.paths().resolve('${RHG_TEST_UNKNOWN}')

    def test_repo_relative_default_is_independent_of_cwd(self):
        paths = self.paths()
        self.assertNotIn('RHG_REPO_ROOT', paths.LEGACY_DEFAULTS)
        for env in ({}, {'RHG_PATHS_LEGACY_DEFAULTS': '1'},
                    {'RHG_PATHS_LEGACY_DEFAULTS': '1', 'RHG_REPO_ROOT': ''}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                self.assertEqual(paths.resolve('${RHG_REPO_ROOT}/input'), str(ROOT / 'input'))
        with patch.dict(os.environ, {'RHG_PATHS_LEGACY_DEFAULTS': '1',
                                     'RHG_REPO_ROOT': '/checkout'}, clear=True):
            self.assertEqual(paths.resolve('${RHG_REPO_ROOT}/input'), '/checkout/input')

    def test_local_review_root_requires_explicit_environment_even_in_legacy_mode(self):
        paths = self.paths()
        self.assertIn('RHG_LOCAL_REVIEW_ROOT', paths.LEGACY_DEFAULTS)
        self.assertIsNone(paths.LEGACY_DEFAULTS['RHG_LOCAL_REVIEW_ROOT'])
        self.assertIn('RHG_LOCAL_REVIEW_ROOT', paths.ENVIRONMENT_KEYS)
        for env in ({}, {'RHG_PATHS_LEGACY_DEFAULTS': '1'},
                    {'RHG_PATHS_LEGACY_DEFAULTS': '1', 'RHG_LOCAL_REVIEW_ROOT': ''}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                with self.assertRaisesRegex(ValueError, 'set RHG_LOCAL_REVIEW_ROOT to'):
                    paths.resolve('${RHG_LOCAL_REVIEW_ROOT}/fallback.json')
        with patch.dict(os.environ, {'RHG_PATHS_LEGACY_DEFAULTS': '1',
                                     'RHG_LOCAL_REVIEW_ROOT': '/review'}, clear=True):
            self.assertEqual(paths.resolve('${RHG_LOCAL_REVIEW_ROOT}/fallback.json'),
                             '/review/fallback.json')

    def test_expansion_does_not_normalize_paths(self):
        with patch.dict(os.environ, {'RHG_LIBRARY_ROOT': '/lib/'}, clear=True):
            self.assertEqual(self.paths().resolve('${RHG_LIBRARY_ROOT}/../x'), '/lib//../x')

    def test_expanded_mapping_key_collision_is_rejected(self):
        with patch.dict(os.environ, {'RHG_LIBRARY_ROOT': '/lib'}, clear=True):
            with self.assertRaisesRegex(ValueError, 'collision'):
                self.paths().resolve({'${RHG_LIBRARY_ROOT}/a': 1, '/lib/a': 2})

    def test_data_roots_survive_case_environment_filter(self):
        import tempfile
        from engine.real_test.run_three_houses import case_environment
        roots = {'RHG_ASSET_AUDIT_ROOT': '/audit', 'RHG_INCOMING_ASSET_ROOT': '/incoming',
                 'RHG_PATHS_LEGACY_DEFAULTS': '1', 'RHG_LOCAL_REVIEW_ROOT': '/review',
                 'RHG_UNRELATED': 'discard'}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, roots, clear=True):
            env = case_environment(folder)
            self.assertEqual(env.get('RHG_ASSET_AUDIT_ROOT'), '/audit')
            self.assertEqual(env.get('RHG_INCOMING_ASSET_ROOT'), '/incoming')
            self.assertEqual(env.get('RHG_PATHS_LEGACY_DEFAULTS'), '1')
            self.assertEqual(env.get('RHG_LOCAL_REVIEW_ROOT'), '/review')
            self.assertNotIn('RHG_UNRELATED', env)

    def test_catalog_checks_content_after_expanding_paths(self):
        import tempfile
        from kitchen_completion_assets import load_catalog
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            asset = directory / 'asset.glb'
            asset.write_bytes(b'geometry')
            evidence = directory / 'evidence.json'
            evidence.write_bytes(b'review')
            sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
            row = dict(asset_id='sample', dimensions_m=[1, 1, 1],
                       canonical_front_axis='+Y', reviewed_installation='floor',
                       canonical_transform=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1],
                       canonical_path='${RHG_ASSET_AUDIT_ROOT}/asset.glb',
                       runtime_path='${RHG_ASSET_AUDIT_ROOT}/asset.glb',
                       asset_sha256=sha(asset), runtime_sha256=sha(asset),
                       evidence=[dict(path='${RHG_ASSET_AUDIT_ROOT}/evidence.json',
                                      sha256=sha(evidence), roles=['source_identity',
                                      'canonical_geometry', 'front', 'installation'])])
            catalog = directory / 'catalog.json'
            catalog.write_text(json.dumps(dict(schema='rhg.kitchen-completion-catalog.v1', assets=[row])))
            with patch.dict(os.environ, {'RHG_ASSET_AUDIT_ROOT': folder}, clear=True):
                rows, check = load_catalog(catalog)
                self.assertEqual(rows[0]['canonical_path'], str(asset))
                self.assertEqual(check['checked_files'][str(asset)], sha(asset))
                asset.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                    load_catalog(catalog)

    def test_blender_entrypoints_bootstrap_from_outside_checkout(self):
        import subprocess
        import sys
        import tempfile
        program = """import builtins, runpy, sys
original_import = builtins.__import__
def stop_at_native(name, *args, **kwargs):
    if name in ('bpy', 'pxr'):
        assert 'rhg_paths' in sys.modules
        raise SystemExit(0)
    return original_import(name, *args, **kwargs)
builtins.__import__ = stop_at_native
runpy.run_path(sys.argv[1], run_name='startup_check')
"""
        scripts = ('decorate_saved_scene.py', 'prepare_supplemental_materials.py')
        with tempfile.TemporaryDirectory() as folder:
            for script in scripts:
                with self.subTest(script=script):
                    result = subprocess.run([sys.executable, '-B', '-c', program, str(ROOT / script)],
                                            cwd=folder, capture_output=True, text=True,
                                            env={'PATH': os.environ.get('PATH', '')}, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_restoration_audit_accepts_recorded_migration_and_rejects_tampering(self):
        import tempfile
        from generation_dependencies import validate_restoration_provenance
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            baseline = root / 'baseline'
            baseline.mkdir()
            source = baseline / 'file.py'
            source.write_bytes(b'original')
            current = root / 'file.py'
            current.write_bytes(b'portable')
            releases = root / 'tools/release'
            releases.mkdir(parents=True)
            patch_file = releases / 'migration.patch.gz'
            patch_file.write_bytes(b'hashed migration evidence')
            sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
            row = dict(path='file.py', origin_path=str(source),
                       origin_sha256=sha(source), size_bytes=source.stat().st_size)
            manifest = dict(schema='rhg.generation_dependencies.v1', baseline_root=str(baseline), restored_files=[row])
            update = dict(before_sha256=sha(source), before_size_bytes=source.stat().st_size,
                          sha256=sha(current), size_bytes=current.stat().st_size)
            receipt = dict(schema='rhg.paths_029_restoration_updates.v1',
                           patch=dict(path='tools/release/migration.patch.gz', sha256=sha(patch_file),
                                      size_bytes=patch_file.stat().st_size), files={'file.py': update})
            receipt_path = releases / 'source_updates.json'
            receipt_path.write_text(json.dumps(receipt))
            result = validate_restoration_provenance(root, manifest)
            self.assertTrue(result['passed'])
            self.assertTrue(result['files'][0]['approved_update'])
            self.assertEqual(result['files'][0]['current_sha256'], sha(current))
            current.write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'current content mismatch'):
                validate_restoration_provenance(root, manifest)
            current.write_bytes(b'portable')
            patch_file.write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'migration patch content mismatch'):
                validate_restoration_provenance(root, manifest)

    def test_trial_shell_reports_missing_root_and_accepts_overrides(self):
        import subprocess
        import tempfile
        script = ROOT.parent / 'tools/rplan/run_trials.sh'
        with tempfile.TemporaryDirectory() as folder:
            base = {'PATH': os.environ.get('PATH', '')}
            command = ['bash', str(script), folder, 'check']
            missing = subprocess.run(command, cwd=folder, env=base, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn('set RHG_WORKSPACE_ROOT to', missing.stderr)
            for env in ({**base, 'RHG_WORKSPACE_ROOT': folder},
                        {**base, 'RHG_TRIAL_HOME': folder, 'RHG_TRIAL_SNAPSHOT': folder,
                         'RHG_TRIAL_DRIVER': str(Path(folder) / 'driver.py')}):
                result = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_rplan_provenance_needs_no_mat_for_selection(self):
        from scene_input import select_rplan
        libraries = [ROOT / f'engine/source/configs/floorplans/rplan_production_{size}.json' for size in (16, 25)]
        if not all(path.is_file() for path in libraries):
            self.skipTest('RPLAN-derived libraries are not bundled (private data)')
        with patch.dict(os.environ, {}, clear=True):
            for library in libraries:
                plan, _ = select_rplan(library, '', seed=23)
                self.assertEqual(plan['rplan_source_file'], '${RPLAN_MAT}')

    def test_demo_library_selection_needs_no_external_data(self):
        from scene_input import DEFAULT_FLOORPLAN_LIBRARY, select_rplan
        with patch.dict(os.environ, {}, clear=True):
            plan, _ = select_rplan(DEFAULT_FLOORPLAN_LIBRARY, '', seed=23)
            self.assertEqual(plan['source'], 'robohome_hand_authored_demo_v1')


if __name__ == '__main__':
    unittest.main()
